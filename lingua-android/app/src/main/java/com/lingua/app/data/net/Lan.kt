package com.lingua.app.data.net

import com.lingua.app.data.course.ReleaseEntry
import com.lingua.app.data.store.UnitAliases
import java.io.InputStream
import java.net.HttpURLConnection
import java.net.URL
import java.net.URLEncoder
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.withContext
import org.json.JSONObject

/** 局域网资源站上的一门课程。 */
data class LanCourse(
    val id: String,
    val title: String,
    val units: Int,
    val subtitleUnits: Int,
    val sizeBytes: Long,
    /** zip = 整包下载后本地解压；json = 只拿 course.json，媒体走外链；catalog = release 入口，需补全单元 */
    val kind: String,
    val path: String,
    /** Hub 系列 revision；旧静态站没有，留空即可。 */
    val rev: String = "",
    val mediaKind: String = "audio",
    val seriesTitle: String = "",
    /** 服务端 unitAliases（旧 unitId -> 新 unitId），随 release 发布下发。 */
    val unitAliases: Map<String, String> = emptyMap()
) {
    /** 资源站内唯一：不同目录下可能有同 id 的两个包。 */
    val key: String get() = path
    val isZip: Boolean get() = kind.equals("zip", true) || path.endsWith(".zip", true)
    val isCatalog: Boolean get() = kind.equals("catalog", true)
    fun sizeText(): String = when {
        sizeBytes <= 0L -> ""
        sizeBytes < 1024 -> "$sizeBytes B"
        sizeBytes < 1024 * 1024 -> "%.0f KB".format(sizeBytes / 1024f)
        else -> "%.1f MB".format(sizeBytes / 1024f / 1024f)
    }
}

data class LanIndex(
    val name: String,
    val courses: List<LanCourse>,
    val revision: String = ""
)

/**
 * 局域网资源站客户端：只做 HTTP 读取，不做教材加工。
 * 服务端是 backend/run.py（旧 tools/webserve/serve.py 也兼容），手机与电脑同一 WiFi 即可。
 */
class LanClient {

    fun baseUrl(host: String, port: Int): String {
        val h = host.trim()
        if (h.startsWith("http://") || h.startsWith("https://")) return h.trimEnd('/')
        val colon = h.lastIndexOf(':')
        val hasPort = colon > 0 && h.substring(colon + 1).toIntOrNull() != null
        return "http://" + if (hasPort) h else "$h:$port"
    }

    private fun url(base: String, path: String): String {
        if (path.startsWith("http://") || path.startsWith("https://")) return path
        return base + "/" + encodePath(path.trimStart('/'))
    }

    private fun encodePath(path: String): String = path.split('/').joinToString("/") {
        URLEncoder.encode(it, "UTF-8").replace("+", "%20")
    }

    /** 探测清单：先试 Hub 的 catalog 指针（OSS 直连模式），再找 /index.json、/lingua.json。 */
    suspend fun probe(host: String, port: Int): Result<LanIndex> = withContext(Dispatchers.IO) {
        val base = baseUrl(host, port)
        var lastError = "连接失败"
        // 1) OSS catalog：/api/v1/catalog 返回 series 指针；为空或旧 Hub 时继续走旧清单
        val catalogTarget = "$base/api/v1/catalog"
        try {
            val text = getText(catalogTarget)
            val parsed = parseCatalog(text)
            if (parsed.courses.isNotEmpty()) {
                RemoteLog.log("Lan", "probe ok $catalogTarget courses=${parsed.courses.size}")
                return@withContext Result.success(parsed)
            }
            lastError = "清单里没有课程"
        } catch (e: Exception) {
            lastError = e.message ?: "连接失败"
            RemoteLog.log("Lan", "catalog probe failed $catalogTarget: $lastError")
        }
        val candidates = listOf("$base/index.json", "$base/lingua.json")
        candidates.forEach { target ->
            try {
                val text = getText(target)
                val parsed = parseIndex(text)
                if (parsed.courses.isNotEmpty()) {
                    RemoteLog.log("Lan", "probe ok $target courses=${parsed.courses.size}")
                    return@withContext Result.success(parsed)
                }
                lastError = "清单里没有课程"
            } catch (e: Exception) {
                lastError = e.message ?: "连接失败"
            }
            RemoteLog.log("Lan", "probe failed $target: $lastError")
        }
        Result.failure(IllegalStateException(lastError))
    }

    /** Hub catalog 指针清单（backend/hub/catalog.py public_payload）。 */
    internal fun parseCatalog(text: String): LanIndex {
        val o = JSONObject(text)
        val arr = o.optJSONArray("series")
        val revision = o.optString("revision")
        val courses = mutableListOf<LanCourse>()
        if (arr != null) {
            for (i in 0 until arr.length()) {
                val c = arr.optJSONObject(i) ?: continue
                val sid = c.optString("seriesId").ifBlank { c.optString("id") }
                val entryUrl = c.optString("entryUrl")
                if (sid.isBlank() || entryUrl.isBlank()) continue
                val title = c.optString("title").ifBlank { sid }
                courses += LanCourse(
                    id = sid,
                    title = title,
                    units = c.optInt("episodeCount", c.optInt("units", 0)),
                    subtitleUnits = if (c.has("subtitleUnits") && !c.isNull("subtitleUnits"))
                        c.optInt("subtitleUnits", 0) else 0,
                    sizeBytes = if (c.has("sizeBytes") && !c.isNull("sizeBytes"))
                        c.optLong("sizeBytes", 0L) else 0L,
                    kind = "catalog",
                    path = entryUrl,
                    rev = c.optString("rev"),
                    mediaKind = c.optString("mediaKind", "audio").ifBlank { "audio" },
                    seriesTitle = title,
                    unitAliases = UnitAliases.fromJson(c.optJSONObject("unitAliases"))
                )
            }
        }
        return LanIndex("Lingua 资源中心", courses, revision)
    }

    /**
     * 兼容两种清单：
     * 1) `tools/webserve/serve.py` 生成的 `{courses:[{path,units,size,...}]}`；
     * 2) langstu 的 `source-site` 清单 `{albums:[{url,unitCount,bytes:{pkg}}]}`。
     */
    private fun parseIndex(text: String): LanIndex {
        val o = JSONObject(text)
        val name = o.optString("name", "局域网资源站")
        val courses = mutableListOf<LanCourse>()

        o.optJSONArray("courses")?.let { arr ->
            for (i in 0 until arr.length()) {
                val c = arr.optJSONObject(i) ?: continue
                val path = c.optString("path")
                if (path.isBlank()) continue
                courses += LanCourse(
                    id = c.optString("id", path.substringAfterLast('/').substringBeforeLast('.')),
                    title = c.optString("title", c.optString("id", path)),
                    units = c.optInt("units", 0),
                    subtitleUnits = c.optInt("subtitleUnits", 0),
                    sizeBytes = c.optLong("size", c.optLong("sizeBytes", 0L)),
                    kind = c.optString("kind", if (path.endsWith(".zip", true)) "zip" else "json"),
                    path = path,
                    rev = c.optString("rev", c.optString("revision")),
                    mediaKind = c.optString("mediaKind", "audio"),
                    seriesTitle = c.optString("seriesTitle", c.optString("title", ""))
                )
            }
        }

        if (courses.isEmpty()) {
            o.optJSONArray("albums")?.let { arr ->
                for (i in 0 until arr.length()) {
                    val c = arr.optJSONObject(i) ?: continue
                    val path = c.optString("url")
                    if (path.isBlank()) continue
                    courses += LanCourse(
                        id = c.optString("id", path.substringAfterLast('/').substringBeforeLast('.')),
                        title = c.optString("title", c.optString("id", path)),
                        units = c.optInt("unitCount", c.optInt("units", 0)),
                        subtitleUnits = 0,
                        sizeBytes = c.optJSONObject("bytes")?.optLong("pkg", 0L) ?: 0L,
                        kind = if (path.endsWith(".zip", true)) "zip" else "json",
                        path = path,
                        rev = c.optString("rev", c.optString("revision")),
                        mediaKind = c.optString("mediaKind", "audio"),
                        seriesTitle = c.optString("seriesTitle", c.optString("title", ""))
                    )
                }
            }
        }
        return LanIndex(name, courses, o.optString("revision"))
    }

    /** 打开 zip 流，调用方负责 close；这里不缓存整包，边下边解压。 */
    suspend fun openStream(
        course: LanCourse,
        host: String,
        port: Int,
        onBytes: (Long) -> Unit = {}
    ): InputStream = withContext(Dispatchers.IO) {
        val base = baseUrl(host, port)
        val conn = connect(url(base, course.path))
        val code = conn.responseCode
        if (code !in 200..299) {
            conn.disconnect()
            throw IllegalStateException("HTTP $code")
        }
        CountingStream(conn.inputStream, onBytes)
    }

    suspend fun fetchCourseJson(course: LanCourse, host: String, port: Int): String =
        withContext(Dispatchers.IO) {
            getText(url(baseUrl(host, port), course.path))
        }

    /** 读取任意 http(s) JSON / 文本资源（OSS 资源或 Hub 接口均可用）。 */
    suspend fun fetchText(target: String): String = withContext(Dispatchers.IO) {
        getText(target)
    }

    /**
     * 拉取 catalog 条目：先取 entry.json，再按 units[].entry 逐个取完整单元 JSON，
     * 合并成 App 可导入的完整课程包文本。所有请求都直连 entry 指向的地址（通常是 OSS）。
     */
    suspend fun fetchCatalogCourse(course: LanCourse, host: String, port: Int): String =
        withContext(Dispatchers.IO) {
            val entryText = getText(url(baseUrl(host, port), course.path))
            ReleaseEntry.hydrateText(entryText) { unitUrl -> getText(unitUrl) }
        }

    private fun getText(target: String): String {
        val conn = connect(target)
        try {
            val code = conn.responseCode
            if (code !in 200..299) throw IllegalStateException("HTTP $code")
            return conn.inputStream.bufferedReader(Charsets.UTF_8).use { it.readText() }
        } finally {
            conn.disconnect()
        }
    }

    private fun connect(target: String): HttpURLConnection =
        (URL(target).openConnection() as HttpURLConnection).apply {
            connectTimeout = 6_000
            readTimeout = 60_000
            instanceFollowRedirects = true
            setRequestProperty("User-Agent", "Lingua/1.0 (personal study)")
            setRequestProperty("Accept", "*/*")
        }

    private class CountingStream(
        private val inner: InputStream,
        private val onBytes: (Long) -> Unit
    ) : InputStream() {
        private var total = 0L

        override fun read(): Int {
            val b = inner.read()
            if (b >= 0) {
                total++
                onBytes(total)
            }
            return b
        }

        override fun read(b: ByteArray, off: Int, len: Int): Int {
            val n = inner.read(b, off, len)
            if (n > 0) {
                total += n
                onBytes(total)
            }
            return n
        }

        override fun available(): Int = inner.available()
        override fun close() = inner.close()
    }
}
