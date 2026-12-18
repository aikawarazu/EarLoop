package com.lingua.app.data.course

import android.content.Context
import android.net.Uri
import android.provider.OpenableColumns
import com.lingua.app.data.store.AppGraph
import com.lingua.app.data.store.UnitAliases
import java.io.BufferedInputStream
import java.io.File
import java.io.InputStream
import java.net.HttpURLConnection
import java.net.URL
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.withContext
import org.json.JSONObject

/** 记录「这门课是从哪个 URL 目录导入的」，用于解析包内相对路径。 */
private const val META_FILE = ".lingua-source.json"

/** 课程列表用的轻量元数据缓存：避免每次启动都把整包 JSON 解析一遍。 */
private const val META_CACHE = ".lingua-meta.json"

data class CourseEntry(
    val id: String,
    val title: String,
    val unitCount: Int,
    val builtIn: Boolean,
    val dir: File?,
    val subtitleUnits: Int = 0,
    val seriesId: String = id,
    val seriesTitle: String = title,
    val mediaKind: String = "audio",
    /** 上次导入时的服务端 rev；空 = 不是从 Hub 同步来的。 */
    val remoteRev: String = "",
    /** 最近一次检查更新看到的 rev；与 remoteRev 不同即“有更新”。 */
    val latestRev: String = ""
) {
    val hasUpdate: Boolean
        get() = remoteRev.isNotBlank() && latestRev.isNotBlank() && remoteRev != latestRev
}

/** `.lingua-source.json`：记录课程来自哪个 Hub 系列、zip 或 URL，用于增量检查。 */
data class RemoteSource(
    val baseUrl: String = "",
    val path: String = "",
    val kind: String = "",
    val title: String = "",
    val rev: String = "",
    val latestRev: String = "",
    val mediaKind: String = "audio",
    val updatedAt: String = "",
    val syncedAt: Long = 0L,
    /** 服务端下发的 unitAliases：旧 unitId -> 新 unitId。 */
    val unitAliases: Map<String, String> = emptyMap()
)

data class ImportedCourse(val pkg: CoursePackage)

/** 一次「更新字幕」的结果：只统计字幕文件，不涉及音频与课程结构。 */
data class SubtitleUpdate(
    val courseId: String,
    val courseTitle: String,
    val units: Int,
    val files: Int,
    val skipped: Int = 0
)

/**
 * 一次导入的结果：允许多个包同时落地，单个包失败不影响其它包。
 * 只有应用里还没有任何课程时才会自动切换过去，否则保持当前课程不被打断。
 */
data class ImportReport(
    val imported: List<ImportedCourse> = emptyList(),
    val errors: List<String> = emptyList()
) {
    val first: CoursePackage? get() = imported.firstOrNull()?.pkg
    val count: Int get() = imported.size

    fun title(): String = when {
        imported.isEmpty() -> "未导入任何课程"
        imported.size == 1 -> "已导入「${imported.first().pkg.title}」${imported.first().pkg.units.size} 课"
        else -> "已导入 ${imported.size} 个课程包"
    }

    fun detail(): String {
        val ok = imported.joinToString(" · ") { "${it.pkg.title}(${it.pkg.units.size})" }
        val bad = errors.joinToString("；")
        return listOf(ok, bad).filter { it.isNotBlank() }.joinToString("\n")
    }
}

/**
 * 课程包注册表：导入的 JSON / zip 原样落到应用私有目录，
 * 只需要 course.json，媒体与字幕走包内相对路径或绝对外链。
 *
 * 多个课程包可以同时存在，互不覆盖；当前生效的课程由 [CourseHolder] 决定。
 */
class CourseRegistry(private val ctx: Context) {
    private val root = File(ctx.applicationContext.filesDir, "courses").apply { mkdirs() }
    private val parsed = HashMap<String, CoursePackage>()
    @Volatile
    private var entriesCache: List<CourseEntry>? = null

    /** 课程包集合变化（导入 / 删除）时递增，UI 据此重新取列表。 */
    private val _listRevision = MutableStateFlow(0)
    val listRevision: StateFlow<Int> = _listRevision

    private fun safe(s: String) = s.replace(Regex("""[^A-Za-z0-9._-]"""), "_")

    @Synchronized
    fun all(): List<CourseEntry> {
        entriesCache?.let { return it }
        val list = mutableListOf<CourseEntry>()
        val built = CourseHolder.builtIn
        if (built.units.isNotEmpty() && !builtInHidden()) {
            list += CourseEntry(
                built.id, built.title, built.units.size, true, null,
                built.unitsWithSubtitles(), built.id, built.title, built.mediaKind
            )
        }
        root.listFiles()
            ?.filter { it.isDirectory && File(it, "course.json").isFile }
            ?.sortedBy { it.name }
            ?.forEach { d ->
                val cached = readCachedEntry(d)
                if (cached != null) {
                    list += cached
                } else {
                    try {
                        val p = CourseParser.parse(
                            File(d, "course.json").readText(),
                            d.absolutePath,
                            savedBaseUrl(d)
                        )
                        parsed[p.id] = p
                        writeCachedEntry(d, p)
                        val remote = readRemote(d)
                        list += CourseEntry(
                            id = p.id,
                            title = p.title,
                            unitCount = p.units.size,
                            builtIn = p.id == built.id,
                            dir = d,
                            subtitleUnits = p.unitsWithSubtitles(),
                            seriesId = p.seriesId.ifBlank { p.id },
                            seriesTitle = p.seriesTitle.ifBlank { p.title },
                            mediaKind = p.mediaKind,
                            remoteRev = remote?.rev.orEmpty(),
                            latestRev = remote?.latestRev.orEmpty()
                        )
                    } catch (e: Exception) {
                        // 损坏的包跳过，不影响其它课程
                    }
                }
            }
        // 同名 id 只保留一条：重复导入同一门课时目录可能不同，
        // 但 LazyColumn 的 key 必须唯一，否则整页会崩。
        val unique = list.distinctBy { it.id }
        entriesCache = unique
        return unique
    }

    /** 读列表用的轻量元数据；没有缓存返回 null，交给完整解析。 */
    private fun readCachedEntry(dir: File): CourseEntry? {
        val f = File(dir, META_CACHE)
        if (!f.isFile) return null
        // 旧版本更新课程时没有重写 META_CACHE，导致标题一直读旧缓存。
        // course.json 比元数据新时强制重新解析，这样升级 APK 后也能自动修复。
        if (File(dir, "course.json").lastModified() > f.lastModified()) return null
        return try {
            val o = JSONObject(f.readText())
            val id = o.optString("id")
            if (id.isBlank()) {
                null
            } else {
                val remote = readRemote(dir)
                CourseEntry(
                    id = id,
                    title = o.optString("title", id),
                    unitCount = o.optInt("unitCount"),
                    builtIn = false,
                    dir = dir,
                    subtitleUnits = o.optInt("subtitleUnits"),
                    seriesId = o.optString("seriesId").ifBlank { id },
                    seriesTitle = o.optString("seriesTitle").ifBlank {
                        o.optString("title", id)
                    },
                    mediaKind = o.optString("mediaKind", "audio"),
                    remoteRev = remote?.rev.orEmpty(),
                    latestRev = remote?.latestRev.orEmpty()
                )
            }
        } catch (e: Exception) {
            null
        }
    }

    private fun writeCachedEntry(dir: File, p: CoursePackage) {
        try {
            File(dir, META_CACHE).writeText(
                JSONObject()
                    .put("id", p.id)
                    .put("title", p.title)
                    .put("unitCount", p.units.size)
                    .put("subtitleUnits", p.unitsWithSubtitles())
                    .put("seriesId", p.seriesId.ifBlank { p.id })
                    .put("seriesTitle", p.seriesTitle.ifBlank { p.title })
                    .put("mediaKind", p.mediaKind)
                    .toString()
            )
        } catch (e: Exception) {
            // 写失败只是下次还要重新解析，不影响功能
        }
    }

    @Synchronized
    fun get(id: String): CoursePackage? {
        if (id.isBlank()) return null
        if (id == CourseHolder.builtIn.id) {
            return if (builtInHidden()) null else CourseHolder.builtIn
        }
        parsed[id]?.let { return it }
        val dir = File(root, safe(id))
        val f = File(dir, "course.json")
        if (!f.isFile) return null
        return try {
            CourseParser.parse(f.readText(), dir.absolutePath, savedBaseUrl(dir))
                .also { parsed[id] = it }
        } catch (e: Exception) {
            null
        }
    }

    /** 内置包在 assets 里，删不掉文件，只能隐藏。 */
    private fun builtInHidden(): Boolean =
        AppGraph.store.state.value.settings.hiddenBuiltIn

    private fun readRemote(dir: File): RemoteSource? = try {
        val f = File(dir, META_FILE)
        if (!f.isFile) {
            null
        } else {
            val o = JSONObject(f.readText())
            RemoteSource(
                baseUrl = o.optString("baseUrl"),
                path = o.optString("path"),
                kind = o.optString("kind"),
                title = o.optString("title"),
                rev = o.optString("rev"),
                latestRev = o.optString("latestRev").ifBlank { o.optString("rev") },
                mediaKind = o.optString("mediaKind", "audio"),
                updatedAt = o.optString("updatedAt"),
                syncedAt = o.optLong("syncedAt", 0L),
                unitAliases = UnitAliases.fromJson(o.optJSONObject("unitAliases"))
            )
        }
    } catch (e: Exception) {
        null
    }

    private fun writeRemote(dir: File, remote: RemoteSource) {
        try {
            dir.mkdirs()
            File(dir, META_FILE).writeText(
                JSONObject()
                    .put("baseUrl", remote.baseUrl)
                    .put("path", remote.path)
                    .put("kind", remote.kind)
                    .put("title", remote.title)
                    .put("rev", remote.rev)
                    .put("latestRev", remote.latestRev)
                    .put("mediaKind", remote.mediaKind)
                    .put("updatedAt", remote.updatedAt)
                    .put("syncedAt", remote.syncedAt)
                    .put("unitAliases", UnitAliases.toJson(remote.unitAliases))
                    .toString()
            )
        } catch (e: Exception) {
            // 元数据失败只影响更新提示，不影响课程本身
        }
    }

    private fun savedBaseUrl(dir: File): String? =
        readRemote(dir)?.baseUrl?.ifBlank { null }

    /** 已安装课程的 unitAliases（用于本地状态与进度文档迁移）。 */
    fun aliasesFor(courseId: String): Map<String, String> {
        if (courseId.isBlank()) return emptyMap()
        return readRemote(File(root, safe(courseId)))?.unitAliases.orEmpty()
    }

    /** 全部已安装课程的别名表：courseId -> (旧 unitId -> 新 unitId)。 */
    fun allUnitAliases(): Map<String, Map<String, String>> {
        val out = LinkedHashMap<String, Map<String, String>>()
        all().forEach { entry ->
            val aliases = aliasesFor(entry.id)
            if (aliases.isNotEmpty()) out[entry.id] = aliases
        }
        return UnitAliases.resolveAliases(out)
    }

    /** 导入/更新完成后记录服务端 rev，下一次检查更新用它判断是否变化。 */
    fun rememberRemote(courseId: String, remote: RemoteSource) {
        if (courseId.isBlank()) return
        val dir = File(root, safe(courseId))
        if (!dir.isDirectory) return
        val old = readRemote(dir)
        val rev = remote.rev.ifBlank { old?.rev.orEmpty() }
        writeRemote(
            dir, remote.copy(
                baseUrl = remote.baseUrl.ifBlank { old?.baseUrl.orEmpty() },
                rev = rev,
                latestRev = remote.latestRev.ifBlank { rev },
                unitAliases = UnitAliases.normalize(
                    old?.unitAliases.orEmpty() + remote.unitAliases
                ),
                syncedAt = System.currentTimeMillis()
            )
        )
        parsed.remove(courseId)
        invalidate()
    }

    /** 只更新“最近看到的 rev”，不改本地已安装 rev，用于教材库的“有更新”徽标。 */
    fun noteLatest(courseId: String, remote: RemoteSource) {
        if (courseId.isBlank()) return
        val dir = File(root, safe(courseId))
        if (!dir.isDirectory) return
        val old = readRemote(dir) ?: RemoteSource()
        writeRemote(
            dir, old.copy(
                path = remote.path.ifBlank { old.path },
                kind = remote.kind.ifBlank { old.kind },
                title = remote.title.ifBlank { old.title },
                latestRev = remote.rev,
                mediaKind = remote.mediaKind.ifBlank { old.mediaKind },
                updatedAt = remote.updatedAt.ifBlank { old.updatedAt },
                unitAliases = if (remote.unitAliases.isNotEmpty()) {
                    UnitAliases.normalize(old.unitAliases + remote.unitAliases)
                } else {
                    old.unitAliases
                }
            )
        )
        invalidate()
    }

    fun unitOf(courseId: String, unitId: String): CourseUnit? =
        get(courseId)?.units?.firstOrNull { it.id == unitId }

    fun titleOf(courseId: String): String =
        get(courseId)?.title ?: courseId.ifBlank { "未知课程" }

    /** 把课程 id|unitId 解析成可显示的文字。 */
    fun describe(courseId: String, unitId: String): Pair<String, String> {
        val pkg = get(courseId)
        val unit = pkg?.units?.firstOrNull { it.id == unitId }
        return (pkg?.title ?: courseId) to (unit?.title ?: unitId)
    }

    /**
     * 把某门课设为「正在播放的课程包」，供播放服务解析单元与音轨。
     * 不再写 settings.activeCourseId：用户会同时学多门教材，
     * 不存在全局唯一的「当前课程」，浏览偏好与播放目标要分开。
     */
    fun activate(id: String): Boolean {
        val pkg = get(id) ?: return false
        CourseHolder.use(pkg)
        return true
    }

    fun remove(id: String) {
        if (id == CourseHolder.builtIn.id) {
            // 内置包来自 assets，删不掉文件，只能标记为隐藏
            AppGraph.store.setSettings(
                AppGraph.store.state.value.settings.copy(hiddenBuiltIn = true)
            )
        } else {
            File(root, safe(id)).deleteRecursively()
            parsed.remove(id)
        }
        invalidate()
        AppGraph.cache.clearCourse(id)
        // 收藏 / 播单 / 计划里指向这门课的条目同时清掉
        AppGraph.store.purgeCourse(id)

        val fallbackId = all().firstOrNull()?.id.orEmpty()
        if (AppGraph.store.state.value.settings.activeCourseId == id) {
            AppGraph.store.setActiveCourse(fallbackId)
        }
        // 删掉的是正在播放（或兜底）的包时，回落到第一门可用课程
        if (CourseHolder.course.id == id) {
            CourseHolder.use(
                fallbackId.takeIf { it.isNotBlank() }?.let { get(it) } ?: CourseParser.empty()
            )
        }
    }

    private fun invalidate() {
        entriesCache = null
        _listRevision.value++
    }

    /**
     * 导入一份课程包文本。sourceDir 不为空时把离线包里的媒体一起复制进来。
     * activate 默认关闭：多资源共存时不打断用户正在听的课。
     */
    fun importText(
        text: String,
        sourceDir: File? = null,
        baseUrl: String? = null,
        remote: RemoteSource? = null
    ): Result<CoursePackage> {
        val body = text.removePrefix("\uFEFF")
        val probe = try {
            CourseParser.parse(body)
        } catch (e: Exception) {
            return Result.failure(IllegalArgumentException("不是合法的课程包 JSON"))
        }
        if (probe.id.isBlank() || probe.units.isEmpty()) {
            return Result.failure(IllegalArgumentException("课程包缺少 id 或 units"))
        }
        if (probe.id == CourseHolder.builtIn.id) {
            return Result.failure(
                IllegalArgumentException("「${CourseHolder.builtIn.title}」已内置在应用里，不用再导入")
            )
        }
        val dest = File(root, safe(probe.id))
        dest.mkdirs()
        // 更新前先记住旧包：媒体 URL 变了要清掉旧缓存，否则会继续播旧文件
        val oldPkg = readInstalled(dest)
        if (sourceDir != null && sourceDir.exists() && sourceDir.absolutePath != dest.absolutePath) {
            sourceDir.copyRecursively(dest, overwrite = true)
        }
        return try {
            File(dest, "course.json").writeText(body)
            val oldRemote = readRemote(dest)
            val effectiveBase = remote?.baseUrl?.ifBlank { baseUrl } ?: baseUrl
            val pkg = CourseParser.parse(body, dest.absolutePath, effectiveBase?.ifBlank { null })
            val mergedAliases = UnitAliases.normalize(
                oldRemote?.unitAliases.orEmpty() +
                    remote?.unitAliases.orEmpty() +
                    pkg.unitAliases
            )
            when {
                remote != null -> writeRemote(
                    dest, remote.copy(
                        baseUrl = effectiveBase.orEmpty(),
                        rev = remote.rev,
                        latestRev = remote.latestRev.ifBlank { remote.rev },
                        unitAliases = mergedAliases,
                        syncedAt = System.currentTimeMillis()
                    )
                )
                !baseUrl.isNullOrBlank() -> writeRemote(
                    dest, RemoteSource(
                        baseUrl = baseUrl, kind = "json", unitAliases = mergedAliases
                    )
                )
                mergedAliases.isNotEmpty() -> writeRemote(
                    dest, (oldRemote ?: RemoteSource()).copy(unitAliases = mergedAliases)
                )
                else -> File(dest, META_FILE).delete()
            }
            dropChangedMedia(oldPkg, pkg)
            // 必须同步刷新列表缓存：否则更新同名课程时 all() 会优先读到
            // 上一次的 META_CACHE，标题/系列名看起来永远不更新。
            writeCachedEntry(dest, pkg)
            parsed[pkg.id] = pkg
            invalidate()
            // 正在浏览/播放的课程被更新时，让 CourseHolder 指向新对象
            if (CourseHolder.course.id == pkg.id) CourseHolder.use(pkg)
            // 服务端下发了单元改名：把本地所有以旧 unitId 为键的记录迁到新 id
            if (mergedAliases.isNotEmpty()) {
                runCatching {
                    AppGraph.store.applyUnitAliases(mapOf(pkg.id to mergedAliases))
                }
            }
            // 只有当前还没有任何课程时才自动激活
            if (CourseHolder.course.units.isEmpty()) {
                AppGraph.store.setActiveCourse(pkg.id)
                CourseHolder.use(pkg)
            }
            Result.success(pkg)
        } catch (e: Exception) {
            Result.failure(e)
        }
    }

    private fun readInstalled(dir: File): CoursePackage? = try {
        val f = File(dir, "course.json")
        if (f.isFile) {
            CourseParser.parse(f.readText(), dir.absolutePath, savedBaseUrl(dir))
        } else {
            null
        }
    } catch (e: Exception) {
        null
    }

    /** 同一单元/轨道的 URL 或字幕变了，缓存必须失效；未变的文件继续复用。 */
    private fun dropChangedMedia(old: CoursePackage?, new: CoursePackage) {
        if (old == null) return
        val oldUnits = old.units.associateBy { it.id }
        val newIds = new.units.map { it.id }.toSet()
        old.units.filter { it.id !in newIds }.forEach { u ->
            u.audio.forEach { AppGraph.cache.clearTrack(new.id, u.id, it) }
        }
        new.units.forEach { u ->
            val oldUnit = oldUnits[u.id]
            val before = oldUnit?.audio?.associateBy { it.variant }.orEmpty()
            // 去广告等操作会同时改时长与媒体 URL；只在时长变化时也强制失效一次。
            if (oldUnit != null && oldUnit.duration != u.duration) {
                u.audio.forEach { AppGraph.cache.clearTrack(new.id, u.id, it) }
            }
            u.audio.forEach { t ->
                val o = before[t.variant]
                if (o == null || o.url != t.url || o.lrc != t.lrc ||
                    o.subtitles.map { "${it.file}|${it.version}|${it.sha256}" } !=
                    t.subtitles.map { "${it.file}|${it.version}|${it.sha256}" }
                ) {
                    AppGraph.cache.clearTrack(new.id, u.id, t)
                }
            }
            before.keys.filter { it !in u.audio.map { t -> t.variant } }.forEach { variant ->
                before[variant]?.let { AppGraph.cache.clearTrack(new.id, u.id, it) }
            }
        }
    }

    /** 批量导入文本包（例如局域网 JSON 清单里的多个包）。 */
    fun importTexts(items: List<Pair<String, File?>>): ImportReport {
        val imported = mutableListOf<ImportedCourse>()
        val errors = mutableListOf<String>()
        val seen = mutableSetOf<String>()
        items.forEach { (text, dir) ->
            importText(text, dir).fold(
                onSuccess = { pkg ->
                    if (seen.add(pkg.id)) imported += ImportedCourse(pkg)
                },
                onFailure = { errors += "${dir?.name ?: "包"}：${it.message ?: "导入失败"}" }
            )
        }
        return ImportReport(imported, errors)
    }

    /** 从系统文件选择器导入（支持一次多选 .json / .zip）。 */
    suspend fun importUris(uris: List<Uri>): ImportReport = withContext(Dispatchers.IO) {
        val imported = mutableListOf<ImportedCourse>()
        val errors = mutableListOf<String>()
        if (uris.isEmpty()) return@withContext ImportReport(errors = listOf("没有选择文件"))

        uris.forEach { uri ->
            val name = displayName(uri)
            try {
                ctx.contentResolver.openInputStream(uri)?.use { raw ->
                    val input = BufferedInputStream(raw)
                    input.mark(4)
                    val head = ByteArray(4)
                    val n = input.read(head)
                    input.reset()
                    val isZip = name.endsWith(".zip", true) ||
                        (n >= 2 && head[0] == 'P'.code.toByte() && head[1] == 'K'.code.toByte())
                    val report = if (isZip) {
                        importZip(input, name)
                    } else {
                        val text = input.bufferedReader(Charsets.UTF_8).use { it.readText() }
                        importText(text).fold(
                            onSuccess = { ImportReport(listOf(ImportedCourse(it))) },
                            onFailure = { ImportReport(errors = listOf("${name.ifBlank { "文件" }}：${it.message}")) }
                        )
                    }
                    imported += report.imported
                    errors += report.errors
                } ?: errors.add("${name.ifBlank { "文件" }}：无法读取")
            } catch (e: Exception) {
                errors += "${name.ifBlank { "文件" }}：${e.message ?: "读取失败"}"
            }
        }
        AppGraph.cache.trimOrphans()
        ImportReport(imported, errors)
    }

    suspend fun importUri(uri: Uri): ImportReport = importUris(listOf(uri))

    /** 从网络流导入 zip（局域网 / 直链），边收边解压，不把整包读进内存。 */
    suspend fun importZip(input: InputStream, hint: String = ""): ImportReport =
        withContext(Dispatchers.IO) {
            val tmp = File(root, "tmp-${System.currentTimeMillis()}")
            try {
                CourseZip.extract(input, tmp)
                val files = CourseZip.findPackages(tmp)
                if (files.isEmpty()) {
                    return@withContext ImportReport(
                        errors = listOf("${hint.ifBlank { "zip" }} 里找不到 course.json")
                    )
                }
                val imported = mutableListOf<ImportedCourse>()
                val errors = mutableListOf<String>()
                val seen = mutableSetOf<String>()
                files.forEach { f ->
                    val text = runCatching { f.readText() }.getOrNull()
                    if (text.isNullOrBlank()) {
                        errors += "${f.name}：读取失败"
                        return@forEach
                    }
                    importText(text, f.parentFile).fold(
                        onSuccess = { pkg ->
                            if (seen.add(pkg.id)) imported += ImportedCourse(pkg)
                        },
                        onFailure = { errors += "${f.name}：${it.message ?: "导入失败"}" }
                    )
                }
                AppGraph.cache.trimOrphans()
                ImportReport(imported, errors)
            } catch (e: Exception) {
                ImportReport(errors = listOf("${hint.ifBlank { "zip" }}：${e.message ?: "解压失败"}"))
            } finally {
                tmp.deleteRecursively()
            }
        }

    /**
     * 从资源站链接导入。相对路径会按 course.json 所在的 URL 目录解析，
     * 因此同一个包既能用绝对外链，也能放在支持目录访问的静态服务上。
     */
    suspend fun importUrl(url: String): Result<CoursePackage> = withContext(Dispatchers.IO) {
        val text = try {
            getUrlText(url)
        } catch (e: Exception) {
            return@withContext Result.failure(IllegalStateException("链接读取失败：${e.message}"))
        }
        // release entry.json 的单元只有入口指针：先补全所有单元再导入
        val fullText = try {
            if (ReleaseEntry.isLazyEntryText(text)) {
                ReleaseEntry.hydrateText(text) { unitUrl -> getUrlText(unitUrl) }
            } else {
                text
            }
        } catch (e: Exception) {
            return@withContext Result.failure(
                IllegalStateException("课程入口读取失败：${e.message}")
            )
        }
        importText(fullText, null, url.substringBeforeLast('/', "").ifBlank { null })
    }

    private fun getUrlText(target: String): String {
        val conn = URL(target).openConnection() as HttpURLConnection
        try {
            conn.connectTimeout = 10_000
            conn.readTimeout = 20_000
            conn.instanceFollowRedirects = true
            conn.setRequestProperty("User-Agent", "Lingua/1.0 (personal study)")
            val code = conn.responseCode
            if (code !in 200..299) throw IllegalStateException("HTTP $code")
            return conn.inputStream.bufferedReader(Charsets.UTF_8).use { it.readText() }
        } finally {
            conn.disconnect()
        }
    }

    /**
     * 从原始链接重新下载这门课的所有外链字幕。
     * 本地包（file://）跳过：它们的字幕随课程包替换，用 [updateSubtitlesFromZip]。
     */
    suspend fun refreshSubtitles(courseId: String): Result<SubtitleUpdate> =
        withContext(Dispatchers.IO) {
            val pkg = get(courseId)
                ?: return@withContext Result.failure(IllegalStateException("课程包不在本机"))
            var files = 0
            var units = 0
            var skipped = 0
            for (u in pkg.units) {
                var touched = false
                for (t in u.audio) {
                    for (p in t.packs()) {
                        val url = pkg.absolute(p.file)
                        if (!url.startsWith("http")) {
                            skipped++
                            continue
                        }
                        val key = lrcCacheKey(t, p)
                        val text = AppGraph.cache.refreshLrc(url, pkg.id, u.id, key)
                        if (text == null) {
                            skipped++
                            continue
                        }
                        files++
                        touched = true
                    }
                }
                if (touched) units++
            }
            if (files == 0) {
                return@withContext Result.failure(
                    IllegalStateException("这门课的字幕在本地课程包里，没有可重新下载的外链；请用课程包 zip 更新")
                )
            }
            Result.success(SubtitleUpdate(pkg.id, pkg.title, units, files, skipped))
        }

    /**
     * 只同步字幕：从新课程包 zip 里取出与已安装课程同 id 的 LRC 覆盖到本地，
     * 不碰 course.json、media/、学习进度与音频缓存。
     */
    suspend fun updateSubtitlesFromZip(uri: Uri, courseId: String): Result<SubtitleUpdate> =
        withContext(Dispatchers.IO) {
            val tmp = File(root, "sub-${System.currentTimeMillis()}")
            try {
                val name = displayName(uri)
                val stream = ctx.contentResolver.openInputStream(uri)
                    ?: return@withContext Result.failure(
                        IllegalStateException("无法读取${if (name.isBlank()) "文件" else "「$name」"}")
                    )
                stream.use { raw ->
                    val input = BufferedInputStream(raw)
                    input.mark(4)
                    val head = ByteArray(4)
                    val n = input.read(head)
                    input.reset()
                    val isZip = name.endsWith(".zip", true) ||
                        (n >= 2 && head[0] == 'P'.code.toByte() && head[1] == 'K'.code.toByte())
                    if (!isZip) {
                        return@withContext Result.failure(
                            IllegalArgumentException("请选择课程包 zip（含 course.json 与 subtitles/）")
                        )
                    }
                    CourseZip.extract(input, tmp)
                }

                val found = CourseZip.findPackages(tmp)
                if (found.isEmpty()) {
                    return@withContext Result.failure(
                        IllegalStateException("zip 里找不到 course.json")
                    )
                }
                val targetFile = found.firstOrNull { f ->
                    runCatching { CourseParser.parse(f.readText()).id }.getOrNull() == courseId
                } ?: return@withContext Result.failure(
                    IllegalStateException("这个包里没有「${titleOf(courseId)}」，请选同一门课的新课程包")
                )
                val srcRoot = targetFile.parentFile
                    ?: return@withContext Result.failure(IllegalStateException("课程包目录异常"))
                val fresh = CourseParser.parse(targetFile.readText(), srcRoot.absolutePath)
                val destRoot = File(root, safe(fresh.id))
                if (!File(destRoot, "course.json").isFile) {
                    return@withContext Result.failure(
                        IllegalStateException("这门课还没导入过，先导入完整课程包")
                    )
                }

                var files = 0
                var units = 0
                for (u in fresh.units) {
                    var touched = false
                    for (t in u.audio) {
                        for (p in t.packs()) {
                            val rel = p.file.trim()
                            if (rel.isBlank() || rel.startsWith("http://") ||
                                rel.startsWith("https://") || rel.startsWith("file://")
                            ) {
                                continue
                            }
                            val from = safeChild(srcRoot, rel) ?: continue
                            val to = safeChild(destRoot, rel) ?: continue
                            if (!from.isFile) continue
                            val ok = runCatching {
                                to.parentFile?.mkdirs()
                                from.copyTo(to, overwrite = true)
                            }.isSuccess
                            if (!ok) continue
                            AppGraph.cache.clearLrc(fresh.id, u.id, lrcCacheKey(t, p))
                            files++
                            touched = true
                        }
                    }
                    if (touched) units++
                }
                if (files == 0) {
                    return@withContext Result.failure(
                        IllegalStateException("新包里没有可同步的本地字幕（外链字幕请用「从原链接重新下载」）")
                    )
                }
                Result.success(SubtitleUpdate(fresh.id, fresh.title, units, files))
            } catch (e: Exception) {
                Result.failure(e)
            } finally {
                tmp.deleteRecursively()
            }
        }

    /** 与播放器一致：v1 默认包沿用 variant，其余字幕包加 #id 后缀，避免互相覆盖。 */
    private fun lrcCacheKey(t: AudioTrack, p: SubtitlePack): String =
        if (p.id == AudioTrack.DEFAULT_PACK_ID) t.variant else "${t.variant}#${p.id}"

    /** 只接受包内相对路径，挡住 ../ 越界写入。 */
    private fun safeChild(root: File, rel: String): File? {
        val base = runCatching { root.canonicalPath }.getOrNull() ?: return null
        val file = File(root, rel)
        val path = runCatching { file.canonicalPath }.getOrNull() ?: return null
        return file.takeIf { path == base || path.startsWith(base + File.separator) }
    }

    private fun displayName(uri: Uri): String = try {
        ctx.contentResolver.query(uri, null, null, null, null)?.use { c ->
            val i = c.getColumnIndex(OpenableColumns.DISPLAY_NAME)
            if (i >= 0 && c.moveToFirst()) c.getString(i) else ""
        } ?: ""
    } catch (e: Exception) {
        ""
    }
}
