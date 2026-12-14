package com.lingua.app.data.store

import android.content.Context
import com.lingua.app.data.course.AudioTrack
import com.lingua.app.data.course.CourseHolder
import com.lingua.app.data.course.CourseUnit
import java.io.File
import java.io.FileOutputStream
import java.net.HttpURLConnection
import java.net.URL
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.ensureActive
import kotlinx.coroutines.withContext

/**
 * 运行时缓存：把课程包里指向的音频 / LRC 原样下载到应用私有目录。
 * 不转码、不改写内容；下载完成后断网也能播。
 *
 * 缓存键固定为 `<课程 id>_<单元 id>_<音轨>`，因此多门课程可以并存，
 * 切换当前课程不会串味（课程删除后可用 [trimOrphans] 清理残留）。
 */
class MediaCache(ctx: Context) {
    private val audioDir = File(ctx.applicationContext.filesDir, "audio").apply { mkdirs() }
    private val lrcDir = File(ctx.applicationContext.filesDir, "lrc").apply { mkdirs() }
    private val inFlight = java.util.concurrent.ConcurrentHashMap.newKeySet<String>()

    private fun safe(s: String) = s.replace(Regex("""[^A-Za-z0-9._-]"""), "_")

    private fun base(courseId: String, unitId: String, variant: String) =
        "${safe(courseId.ifBlank { CourseHolder.course.id })}_${safe(unitId)}_${safe(variant)}"

    private fun localFile(url: String): File? =
        if (url.startsWith("file://")) runCatching { File(java.net.URI(url)) }.getOrNull() else null

    fun audioFile(courseId: String, unitId: String, variant: String,
                  ext: String = "mp3"): File =
        File(audioDir, base(courseId, unitId, variant) + "." + ext)

    fun cachedAudio(courseId: String, unitId: String, variant: String,
                    ext: String = "mp3"): File? =
        audioFile(courseId, unitId, variant, ext).takeIf { it.exists() && it.length() > 0 }

    fun audioFile(unitId: String, variant: String): File? =
        cachedAudio(CourseHolder.course.id, unitId, variant)

    fun lrcFile(courseId: String, unitId: String, variant: String): File =
        File(lrcDir, base(courseId, unitId, variant) + ".lrc")

    fun localLrc(courseId: String, unitId: String, variant: String): String? = try {
        lrcFile(courseId, unitId, variant).takeIf { it.exists() }?.readText()
    } catch (e: Exception) {
        null
    }

    fun localLrc(unitId: String, variant: String): String? =
        localLrc(CourseHolder.course.id, unitId, variant)

    fun isCached(courseId: String, unitId: String, variant: String,
                 ext: String = "mp3") =
        cachedAudio(courseId, unitId, variant, ext) != null

    fun isCached(unitId: String, variant: String) =
        isCached(CourseHolder.course.id, unitId, variant)

    /** 一课可能同时有音频/视频多轨，任一轨已缓存就算离线可播。 */
    fun isUnitCached(courseId: String, unit: CourseUnit): Boolean =
        unit.audio.any { isCached(courseId, unit.id, it.variant, it.extension()) }

    /**
     * 清理一条轨道的音频，以及它的所有字幕包缓存。
     * 播放器对多字幕包使用的 key 是 `<variant>#<packId>`（safe 后变成 `<variant>_<packId>`），
     * 旧版 clear() 只删了 `<variant>.lrc`，导致去广告后仍然命中旧字幕。
     */
    fun clearTrack(courseId: String, unitId: String, track: AudioTrack) {
        clear(courseId, unitId, track.variant)
        track.packs().forEach { p ->
            val key = if (p.id == AudioTrack.DEFAULT_PACK_ID) {
                track.variant
            } else {
                "${track.variant}#${p.id}"
            }
            clearLrc(courseId, unitId, key)
        }
    }

    /** 清理一课的音频、视频与字幕；不同 variant 可能对应不同扩展名。 */
    fun clearUnit(courseId: String, unit: CourseUnit) {
        unit.audio.forEach { clearTrack(courseId, unit.id, it) }
    }

    fun cachedCount(courseId: String): Int {
        val prefix = safe(courseId) + "_"
        return audioDir.listFiles()?.count {
            it.name.startsWith(prefix) && !it.name.endsWith(".part")
        } ?: 0
    }

    fun cachedCount(): Int = cachedCount(CourseHolder.course.id)

    fun totalBytes(): Long =
        (audioDir.listFiles()?.sumOf { it.length() } ?: 0L) +
            (lrcDir.listFiles()?.sumOf { it.length() } ?: 0L)

    fun courseBytes(courseId: String): Long {
        val prefix = safe(courseId.ifBlank { CourseHolder.course.id }) + "_"
        val a = audioDir.listFiles()?.filter { it.name.startsWith(prefix) }?.sumOf { it.length() } ?: 0L
        val l = lrcDir.listFiles()?.filter { it.name.startsWith(prefix) }?.sumOf { it.length() } ?: 0L
        return a + l
    }

    fun clear(courseId: String, unitId: String, variant: String) {
        val b = base(courseId, unitId, variant)
        audioDir.listFiles()?.filter { it.name.startsWith("$b.") }?.forEach { it.delete() }
        File(lrcDir, "$b.lrc").delete()
    }

    fun clear(unitId: String, variant: String) = clear(CourseHolder.course.id, unitId, variant)

    fun clearAll() {
        audioDir.listFiles()?.forEach { it.delete() }
        lrcDir.listFiles()?.forEach { it.delete() }
    }

    fun clearCourse(courseId: String) {
        val prefix = safe(courseId) + "_"
        audioDir.listFiles()?.filter { it.name.startsWith(prefix) }?.forEach { it.delete() }
        lrcDir.listFiles()?.filter { it.name.startsWith(prefix) }?.forEach { it.delete() }
    }

    /** 删除已不存在的课程留下的缓存文件。 */
    fun trimOrphans() {
        val alive = runCatching { AppGraph.registry.all().map { safe(it.id) + "_" } }.getOrDefault(emptyList())
        if (alive.isEmpty()) return
        audioDir.listFiles()?.forEach { f ->
            if (alive.none { f.name.startsWith(it) }) f.delete()
        }
        lrcDir.listFiles()?.forEach { f ->
            if (alive.none { f.name.startsWith(it) }) f.delete()
        }
    }

    /** 清掉上次下载中断留下的 .part 文件。 */
    fun clearStalePart(courseId: String, unitId: String, variant: String) {
        val b = base(courseId, unitId, variant)
        audioDir.listFiles()?.filter {
            it.name.startsWith("$b.") && it.name.endsWith(".part")
        }?.forEach { it.delete() }
    }

    /** 取字幕文本：优先本地缓存，否则联网下载并落盘。失败返回 null，播放本身不受影响。 */
    suspend fun ensureLrc(url: String, courseId: String, unitId: String, variant: String): String? {
        localLrc(courseId, unitId, variant)?.let { return it }
        if (url.isBlank()) return null
        val text = fetchText(url) ?: return null
        try {
            lrcFile(courseId, unitId, variant).writeText(text)
        } catch (e: Exception) {
            // 缓存失败仍可用本次下载结果
        }
        return text
    }

    suspend fun ensureLrc(url: String, unitId: String, variant: String): String? =
        ensureLrc(url, CourseHolder.course.id, unitId, variant)

    /**
     * 强制重新拉取字幕：忽略已有缓存，成功后覆盖落盘。
     * 给「更新字幕」用，避免 ensureLrc 命中旧缓存导致时间戳永远更新不了。
     */
    suspend fun refreshLrc(url: String, courseId: String, unitId: String, variant: String): String? {
        if (url.isBlank()) return null
        val text = fetchText(url) ?: return null
        try {
            lrcFile(courseId, unitId, variant).writeText(text)
        } catch (e: Exception) {
            // 落盘失败仍可用本次结果
        }
        return text
    }

    /** 删掉某条字幕缓存，下次播放会重新从课程包 / 外链读取。 */
    fun clearLrc(courseId: String, unitId: String, variant: String) {
        runCatching { lrcFile(courseId, unitId, variant).delete() }
    }

    /** 后台预取音频/视频；已缓存则直接返回。 */
    suspend fun ensureAudio(url: String, courseId: String, unitId: String,
                            variant: String, ext: String = "mp3"): File? {
        cachedAudio(courseId, unitId, variant, ext)?.let { return it }
        if (url.isBlank()) return null
        val key = base(courseId, unitId, variant) + "." + ext
        if (!inFlight.add(key)) return null
        try {
            val target = File(audioDir, key)
            val tmp = File(audioDir, "$key.part")
            if (tmp.exists() && System.currentTimeMillis() - tmp.lastModified() > 600_000L) {
                tmp.delete()
            }
            val ok = fetchToFile(url, tmp)
            return if (ok && tmp.length() > 0 && tmp.renameTo(target)) target else {
                tmp.delete()
                null
            }
        } finally {
            inFlight.remove(key)
        }
    }

    suspend fun ensureAudio(url: String, unitId: String, variant: String,
                            ext: String = "mp3"): File? =
        ensureAudio(url, CourseHolder.course.id, unitId, variant, ext)

    private suspend fun fetchText(url: String): String? = withContext(Dispatchers.IO) {
        localFile(url)?.let { f ->
            return@withContext runCatching { f.readText(Charsets.UTF_8) }.getOrNull()
        }
        var conn: HttpURLConnection? = null
        try {
            conn = open(url)
            if (conn.responseCode !in 200..299) return@withContext null
            conn.inputStream.bufferedReader(Charsets.UTF_8).use { it.readText() }
        } catch (e: CancellationException) {
            throw e
        } catch (e: Exception) {
            null
        } finally {
            conn?.disconnect()
        }
    }

    private suspend fun fetchToFile(url: String, dest: File): Boolean = withContext(Dispatchers.IO) {
        localFile(url)?.let { f ->
            return@withContext runCatching {
                f.copyTo(dest, overwrite = true)
                dest.length() > 0
            }.getOrDefault(false)
        }
        var conn: HttpURLConnection? = null
        try {
            conn = open(url)
            if (conn.responseCode !in 200..299) return@withContext false
            conn.inputStream.use { input ->
                FileOutputStream(dest).use { out ->
                    // 分块读写，顺便检查协程是否已取消；否则点“停止”要等整首下载完。
                    val buf = ByteArray(32 * 1024)
                    while (true) {
                        ensureActive()
                        val n = input.read(buf)
                        if (n <= 0) break
                        out.write(buf, 0, n)
                    }
                }
            }
            true
        } catch (e: CancellationException) {
            dest.delete()
            throw e
        } catch (e: Exception) {
            dest.delete()
            false
        } finally {
            conn?.disconnect()
        }
    }

    private fun open(url: String): HttpURLConnection =
        (URL(url).openConnection() as HttpURLConnection).apply {
            connectTimeout = 8_000
            readTimeout = 25_000
            instanceFollowRedirects = true
            setRequestProperty("User-Agent", "Lingua/1.0 (personal study)")
        }
}
