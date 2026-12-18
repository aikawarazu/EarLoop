package com.lingua.app.data.course

import android.net.Uri
import java.io.File
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import org.json.JSONArray
import org.json.JSONObject

/**
 * 一个音频可以挂多个字幕包（不同语言 / 不同分段方案）。
 * v1 的 `audio[].lrc` 会自动折成一个 id="default" 的包，播放器只认 [packs]。
 */
data class SubtitlePack(
    val id: String,
    val label: String,
    val lang: String,
    val translation: String,
    val file: String,
    val version: Int = 0,
    val sha256: String = "",
    val segmentation: Segmentation = Segmentation()
)

/** 智能分段配置：explicit 用工具标注好的段，auto 由客户端按参数聚合。 */
data class Segmentation(
    val mode: String = "auto",                 // explicit | auto
    val ranges: List<SegRange> = emptyList(),  // explicit：句索引区间，end 不含
    val maxSentences: Int = 4,
    val maxDurationMs: Long = 20_000L,
    val breakOnPauseMs: Long = 900L,
    val breakOnSentenceEnd: Boolean = true,
    val chapters: List<ChapterRange> = emptyList(),  // AI 生成的大章，end 不含
    val chapterMinutes: Int = 5
) {
    fun resolvedMode(): String =
        if (mode == "explicit" && ranges.isNotEmpty()) "explicit" else "auto"
}

/** 半开区间 [startSeg, endSeg)，单位是字幕包里的句子序号（0 基）。 */
data class SegRange(val startSeg: Int, val endSeg: Int)

/** AI 生成的大章：半开区间 + 标题，供章节循环和切章使用。 */
data class ChapterRange(val startSeg: Int, val endSeg: Int, val label: String = "")

/** 外链视频（B 站等）：只读，播放交给 WebView / Intent，不进本地缓存。 */
data class VideoRef(
    val provider: String = "",
    val bvid: String = "",
    val page: Int = 0,
    val title: String = "",
    val embed: String = "",
    val watch: String = "",
    val url: String = ""
)

data class AudioTrack(
    val variant: String,
    val label: String,
    val url: String,
    val lrc: String,
    val subtitles: List<SubtitlePack> = emptyList(),
    /** audio | video；Langial 扩展，langstu 仍把 audio[] 当轨道列表。 */
    val kind: String = "audio",
    val poster: String = "",
    val mime: String = "",
    val duration: Double = 0.0
) {
    fun isVideo(): Boolean = kind == "video"

    /** 缓存文件扩展名：优先 URL，其次 mime；拿不到时交给 ExoPlayer 嗅探。 */
    fun extension(): String {
        val clean = url.substringBefore('?').substringBefore('#')
        val ext = clean.substringAfterLast('.', "").lowercase()
        if (ext in setOf("mp3", "m4a", "aac", "wav", "flac", "ogg", "opus",
                "mp4", "m4v", "webm", "mkv", "mov")) return ext
        return when {
            mime.contains("mp4") -> "mp4"
            mime.contains("webm") -> "webm"
            mime.contains("mpeg") || mime.contains("mp3") -> "mp3"
            mime.contains("wav") -> "wav"
            mime.contains("ogg") || mime.contains("opus") -> "ogg"
            else -> "mp3"
        }
    }

    /** v2 优先；没有 subtitles 时把 v1 的 lrc 当成唯一默认包。 */
    fun packs(): List<SubtitlePack> {
        val explicit = subtitles.filter { it.file.isNotBlank() }
        if (explicit.isNotEmpty()) return explicit
        return if (lrc.isNotBlank()) {
            listOf(SubtitlePack(id = DEFAULT_PACK_ID, label = "默认", lang = "", translation = "", file = lrc))
        } else {
            emptyList()
        }
    }

    fun pack(id: String): SubtitlePack? =
        packs().firstOrNull { it.id == id }

    fun selectedPack(id: String): SubtitlePack? = pack(id) ?: packs().firstOrNull()

    companion object {
        const val DEFAULT_PACK_ID = "default"
    }
}

data class CourseUnit(
    val id: String,
    val index: Int,
    val title: String,
    val lessonLabel: String,
    val audio: List<AudioTrack>,
    val contentRef: String,
    val mediaKind: String = "audio",
    val poster: String = "",
    val duration: Double = 0.0,
    val video: VideoRef? = null
)

data class UnitGroup(
    val id: String,
    val title: String,
    val from: Int,
    val to: Int
)

data class CoursePackage(
    val schemaVersion: Int,
    val id: String,
    val title: String,
    val subtitle: String,
    val level: String,
    val license: String,
    val audioNote: String,
    val groups: List<UnitGroup>,
    val units: List<CourseUnit>,
    val mediaKind: String = "audio",
    /** 离线资源包解压目录；为 null 时表示课程包里的 url 都是绝对外链。 */
    val baseDir: String? = null,
    /** 从 URL / 局域网导入时记住 course.json 所在目录，用于解析相对路径。 */
    val baseUrl: String? = null,
    /** 系列分组；缺省时退回 id/title，旧包行为不变。 */
    val seriesId: String = "",
    val seriesTitle: String = "",
    /** 服务端发布 release 时的单元改名表：旧 unitId -> 新 unitId。 */
    val unitAliases: Map<String, String> = emptyMap()
) {
    /** 相对路径按本包目录（或来源 URL 前缀）解析；绝对 URL 原样返回。 */
    fun absolute(path: String): String {
        if (path.isBlank()) return path
        if (path.startsWith("http://") || path.startsWith("https://") || path.startsWith("file://")) {
            return path
        }
        baseDir?.let { return Uri.fromFile(File(it, path)).toString() }
        baseUrl?.let { base ->
            if (base.isBlank()) return path
            return base.trimEnd('/') + "/" + path.trimStart('/')
        }
        return path
    }

    /** 带逐句时间轴的单元数（任一字幕包有文件即算）。 */
    fun unitsWithSubtitles(): Int = units.count { u -> u.audio.any { it.packs().isNotEmpty() } }
}

/**
 * 只把用户提供的 NCE1 课程包 JSON 原样读成内存对象。
 * 不改写 schema、不生成新包、不补内容；缺失字段一律留空。
 */
object CourseParser {
    fun parse(json: String, baseDir: String? = null, baseUrl: String? = null): CoursePackage {
        val r = JSONObject(json)
        val source = r.optJSONObject("source")

        val groups = mutableListOf<UnitGroup>()
        r.optJSONArray("groups")?.let { arr ->
            for (i in 0 until arr.length()) {
                val g = arr.optJSONObject(i) ?: continue
                val range = g.optJSONArray("range")
                groups += UnitGroup(
                    id = g.optString("id"),
                    title = g.optString("title"),
                    from = range?.optInt(0, 0) ?: 0,
                    to = range?.optInt(1, 0) ?: 0
                )
            }
        }

        val units = mutableListOf<CourseUnit>()
        r.optJSONArray("units")?.let { arr ->
            for (i in 0 until arr.length()) {
                val u = arr.optJSONObject(i) ?: continue
                val tracks = mutableListOf<AudioTrack>()
                u.optJSONArray("audio")?.let { a ->
                    for (j in 0 until a.length()) {
                        val t = a.optJSONObject(j) ?: continue
                        tracks += AudioTrack(
                            variant = t.optString("variant"),
                            label = t.optString("label"),
                            url = t.optString("url"),
                            lrc = t.optString("lrc"),
                            subtitles = parseSubtitles(t.optJSONArray("subtitles")),
                            kind = t.optString("kind", "audio").ifBlank { "audio" },
                            poster = t.optString("poster"),
                            mime = t.optString("mime"),
                            duration = t.optDouble("duration", 0.0)
                        )
                    }
                }
                val v = u.optJSONObject("video")
                val video = v?.let {
                    VideoRef(
                        provider = it.optString("provider"),
                        bvid = it.optString("bvid"),
                        page = it.optInt("page", 0),
                        title = it.optString("title"),
                        embed = it.optString("embed"),
                        watch = it.optString("watch"),
                        url = it.optString("url")
                    )
                }
                units += CourseUnit(
                    id = u.optString("id"),
                    index = u.optInt("index", i + 1),
                    title = u.optString("title"),
                    lessonLabel = u.optString("lessonLabel"),
                    audio = tracks,
                    contentRef = u.optString("contentRef"),
                    mediaKind = u.optString("mediaKind", "audio").ifBlank { "audio" },
                    poster = u.optString("poster"),
                    duration = u.optDouble("duration", 0.0),
                    video = video
                )
            }
        }

        return CoursePackage(
            schemaVersion = r.optInt("schemaVersion", 1),
            id = r.optString("id"),
            title = r.optString("title"),
            subtitle = r.optString("subtitle"),
            level = r.optString("level"),
            license = source?.optString("license").orEmpty(),
            audioNote = source?.optString("audio").orEmpty(),
            groups = groups,
            units = units,
            mediaKind = r.optString("mediaKind", "audio").ifBlank { "audio" },
            baseDir = baseDir,
            baseUrl = baseUrl,
            seriesId = r.optString("seriesId").ifBlank { r.optString("id") },
            seriesTitle = r.optString("seriesTitle").ifBlank { r.optString("title") },
            unitAliases = com.lingua.app.data.store.UnitAliases.fromJson(
                r.optJSONObject("unitAliases")
            )
        )
    }

    /**
     * audio[].subtitles[]：一个音频对应多个字幕包，可增删改；
     * 缺省 file 时兼容 lrc 字段，老包也能直接升级。
     */
    private fun parseSubtitles(arr: JSONArray?): List<SubtitlePack> {
        if (arr == null || arr.length() == 0) return emptyList()
        val out = mutableListOf<SubtitlePack>()
        for (i in 0 until arr.length()) {
            val s = arr.optJSONObject(i) ?: continue
            val file = s.optString("file").ifBlank { s.optString("lrc") }
            if (file.isBlank()) continue
            val id = s.optString("id").ifBlank { "pack${i + 1}" }
            out += SubtitlePack(
                id = id,
                label = s.optString("label").ifBlank { id },
                lang = s.optString("lang"),
                translation = s.optString("translation"),
                file = file,
                version = s.optInt("version", 0),
                sha256 = s.optString("sha256"),
                segmentation = parseSegmentation(s.optJSONObject("segmentation"))
            )
        }
        return out
    }

    private fun parseSegmentation(o: JSONObject?): Segmentation {
        if (o == null) return Segmentation()
        val ranges = mutableListOf<SegRange>()
        o.optJSONArray("paragraphs")?.let { arr ->
            for (i in 0 until arr.length()) {
                val p = arr.optJSONObject(i)
                ranges += if (p == null) {
                    SegRange(-1, -1)
                } else {
                    SegRange(rangeIndex(p.opt("start")), rangeIndex(p.opt("end")))
                }
            }
        }
        if (ranges.isEmpty()) {
            // 简写：breaks 是每段结束的句索引（不含），例如 [3, 7, 12]
            o.optJSONArray("breaks")?.let { arr ->
                var from = 0
                for (i in 0 until arr.length()) {
                    val to = arr.optInt(i, -1)
                    if (to > from) {
                        ranges += SegRange(from, to)
                        from = to
                    }
                }
            }
        }
        val chapters = mutableListOf<ChapterRange>()
        o.optJSONArray("chapters")?.let { arr ->
            for (i in 0 until arr.length()) {
                val c = arr.optJSONObject(i) ?: continue
                val from = rangeIndex(c.opt("start"))
                val to = rangeIndex(c.opt("end"))
                if (to > from) {
                    chapters += ChapterRange(from, to, c.optString("label").trim())
                }
            }
        }
        val mode = o.optString("mode").trim().lowercase()
        return Segmentation(
            mode = if (mode == "explicit" || mode == "manual") "explicit" else "auto",
            ranges = ranges,
            maxSentences = o.optInt("maxSentences", 4).coerceIn(1, 50),
            maxDurationMs = o.optLong("maxDurationMs", 20_000L).coerceIn(1_000L, 600_000L),
            breakOnPauseMs = o.optLong("breakOnPauseMs", 900L).coerceIn(0L, 60_000L),
            breakOnSentenceEnd = o.optBoolean("breakOnSentenceEnd", true),
            chapters = chapters,
            chapterMinutes = o.optInt("chapterMinutes", 5).coerceIn(1, 60)
        )
    }

    private fun rangeIndex(value: Any?): Int {
        val number = when (value) {
            is Number -> value.toDouble()
            is String -> value.toDoubleOrNull()
            else -> null
        } ?: return -1
        return if (number.isFinite() && number % 1.0 == 0.0) number.toInt() else -1
    }

    fun empty() = CoursePackage(1, "", "", "", "", "", "", emptyList(), emptyList())
}

/** 全局单例：当前生效的课程包；切换时发 revision，UI 据此整体重建。 */
object CourseHolder {
    @Volatile
    var course: CoursePackage = CourseParser.empty()
        private set

    @Volatile
    var builtIn: CoursePackage = CourseParser.empty()
        private set

    private val _revision = MutableStateFlow(0)
    val revision: StateFlow<Int> = _revision

    fun setBuiltIn(pkg: CoursePackage) {
        builtIn = pkg
        use(pkg)
    }

    fun load(assetText: String) = setBuiltIn(CourseParser.parse(assetText))

    /** 同一个包重复调用不再触发整屏重建，只在真正换课时发 revision。 */
    fun use(pkg: CoursePackage) {
        if (course.id != pkg.id) _revision.value++
        course = pkg
    }

    /** 相对路径按离线包目录解析成本地 file:// URI；绝对 URL 原样返回。 */
    fun absolute(path: String): String = course.absolute(path)

    fun unit(id: String): CourseUnit? = course.units.firstOrNull { it.id == id }
    fun unitAt(index: Int): CourseUnit? = course.units.firstOrNull { it.index == index }
    fun nextIndex(index: Int): Int? = course.units.firstOrNull { it.index > index }?.index
    fun prevIndex(index: Int): Int? = course.units.lastOrNull { it.index < index }?.index
    fun trackOf(unit: CourseUnit, variant: String): AudioTrack =
        unit.audio.firstOrNull { it.variant == variant } ?: unit.audio.firstOrNull()
        ?: AudioTrack("", "", "", "")
}

fun JSONArray?.orEmpty(): JSONArray = this ?: JSONArray()
