package com.lingua.app.data.store

import android.content.Context
import com.lingua.app.data.course.CourseHolder
import com.lingua.app.data.plan.PlanEngine
import java.io.File
import java.nio.file.AtomicMoveNotSupportedException
import java.nio.file.Files
import java.nio.file.StandardCopyOption
import java.time.LocalDate
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import org.json.JSONArray
import org.json.JSONObject

/** 收藏 / 播单 / 计划条目只存来源引用，不含教材内容。seg = -1 表示整课。 */
data class Ref(val unitId: String, val seg: Int, val courseId: String = "")

data class Playlist(val id: String, val name: String, val refs: List<Ref>)

data class Settings(
    val skipMode: String = "sentence",       // sentence | lesson
    val displayMode: String = "full",        // full | title | hidden（完全隐身）
    /** 部分车机把 Artist 行放在歌名上方；蓝牙 A2DP 连接时交换 Title/Artist。 */
    val btSwap: Boolean = true,
    val btPause: Boolean = true,
    val sentenceMode: Boolean = false,
    val variant: String = "new",
    val goalMinutes: Int = 15,
    val speed: Float = 1.0f,
    val loopMode: String = "off",            // off | sentence | chapter | lesson | queue
    /** 单句循环时每句读几遍：0 = 不限，1..N = 读够 N 遍自动下一句。 */
    val sentenceRepeat: Int = 0,
    /** 当前选中的字幕包 id（同一音频可挂多个）；空 = 第一个包。 */
    val subtitleId: String = "",
    /** 字幕显示粒度：逐句或按语义段分组，播放与精听页共用。 */
    val subGranularity: String = "sentence",
    /** 字幕行时间精确到毫秒并显示起止区间：04:40.140 → 04:50.760。 */
    val preciseSubtitleTime: Boolean = false,
    /** 字幕偏移（毫秒）：正数 = 字幕整体延后出现，负数 = 提前。精度 50ms。 */
    val subtitleOffsetMs: Int = 0,
    val secureScreen: Boolean = false,       // 隐藏最近任务预览 / 禁止截屏（默认允许截图）
    val activeCourseId: String = "nce1",     // 教材库上次翻到哪本（纯浏览偏好）
    /** 用户把应用自带的第一册删掉了；内置包不占磁盘，只能靠这个开关隐藏。 */
    val hiddenBuiltIn: Boolean = false,
    val lanHost: String = "",                // 局域网资源站地址（IP 或固定名字 langsync.local）
    val lanPort: Int = 31366,
    /** 最近播放的显示范围：today | yesterday | all | 1..365（最近 N 天，含今天）。 */
    val recentRange: String = "today",
    /** 最近播放自定义天数的上次选择（1..365），用于入口 chip 文案与弹层初值。 */
    val recentCustomDays: Int = RECENT_CUSTOM_DAYS_DEFAULT,
    /** 字幕语言显示：both（英文+中文）| en | zh。默认保持原有展示。 */
    val subtitleDisplay: String = "both"
) {
    companion object {
        const val RECENT_DAYS_MIN = 1
        const val RECENT_DAYS_MAX = 365
        const val RECENT_CUSTOM_DAYS_DEFAULT = 7

        fun normalizeGranularity(value: String?): String =
            if (value == "chapter") "chapter" else "sentence"

        /**
         * 合法值：today | yesterday | all | 1..365 的整数字符串。
         * 数字档统一规整成无前导零的十进制，越界 / 无法识别回退 today。
         */
        fun normalizeRecentRange(value: String?): String {
            val v = value?.trim().orEmpty()
            if (v == "today" || v == "yesterday" || v == "all") return v
            val days = v.toIntOrNull() ?: return "today"
            return if (days in RECENT_DAYS_MIN..RECENT_DAYS_MAX) days.toString() else "today"
        }

        fun normalizeRecentCustomDays(value: Int): Int =
            value.coerceIn(RECENT_DAYS_MIN, RECENT_DAYS_MAX)

        fun normalizeSubtitleDisplay(value: String?): String = when (value) {
            "en", "zh" -> value
            else -> "both"
        }

        /** 切什么：句 | 章 | 课。与 loopMode（听法）互不干扰。 */
        fun normalizeSkipMode(value: String?): String = when (value) {
            "chapter", "lesson" -> value
            else -> "sentence"
        }

        /**
         * 听法：lesson 即「单曲循环」（当前课播完从头再来），与 sentence/chapter/queue 并列；
         * 无法识别的旧值统一归一到 off，避免显示与行为不一致。
         */
        fun normalizeLoopMode(value: String?): String = when (value) {
            "sentence", "chapter", "lesson", "queue" -> value
            else -> "off"
        }
    }
}

/**
 * 字幕偏移的精度与取值范围：每次调节 0.05 秒（50ms），
 * 超过半分钟基本没有可用性，顺带挡住误触连点。
 */
object SubtitleOffset {
    const val STEP_MS = 50
    const val LIMIT_MS = 30_000

    /** 统一入口：夹到范围内并对齐到 50ms 整数倍。 */
    fun clamp(ms: Int): Int =
        (ms.coerceIn(-LIMIT_MS, LIMIT_MS) / STEP_MS) * STEP_MS

    /** 显示用：+0.15 s / 0.00 s / -0.05 s。 */
    fun fmt(ms: Int): String {
        val v = ms / 1000f
        return when {
            ms > 0 -> "+%.2f s".format(java.util.Locale.US, v)
            ms < 0 -> "%.2f s".format(java.util.Locale.US, v)
            else -> "0.00 s"
        }
    }
}

/**
 * 一条「跳过今天」记录。`on=false` 不是删除，而是撤销——
 * 跨端同步要靠它把撤销传播出去，所以必须保留 key 并带上操作时间。
 */
data class Skipped(val at: Long = 0L, val on: Boolean = true)

/**
 * 学习计划：只存参数 + 快照的单元顺序 + 完成记录，日程由 [PlanEngine] 纯函数推算。
 * units 里的每一项是 "课程 id|单元 id" 快照，保证中途导入新课程不会打乱既有安排。
 *
 * [removed] 里的单元仍留在 [units] 中占位：移出一门课不会让后面的单元整体前移，
 * 重新加回来时也回到原来的位置。
 */
data class Plan(
    val startDate: String = LocalDate.now().toString(),
    val dailyNew: Int = 3,
    val intervals: List<Int> = listOf(1, 2, 4, 7, 15),
    val maxDaily: Int = 12,
    val units: List<String> = emptyList(),
    val done: Map<String, Long> = emptyMap(),
    /** 从计划移出的 "课程 id|单元 id"；记录保留，只是不再排进日程。 */
    val removed: Set<String> = emptySet(),
    /** "课程 id|单元 id|第几次" -> 跳过记录；跳过的项今天不播、明天作为补项回来。 */
    val skipped: Map<String, Skipped> = emptyMap(),
    val createdAt: Long = 0L,
    /** 计划参数最后一次修改时间；跨端同步参数时按它取最新，done 仍然取并集。 */
    val updatedAt: Long = 0L,
    /** 当天固定清单：只在当天首次进入时生成，听完只改 done，不再重排。 */
    val todayDate: String = "",
    val todayTaskKeys: List<String> = emptyList()
) {
    fun unitKey(courseId: String, unitId: String) = "$courseId|$unitId"
    fun taskKey(courseId: String, unitId: String, stage: Int) = "$courseId|$unitId|$stage"
    fun isDone(courseId: String, unitId: String, stage: Int) =
        done.containsKey(taskKey(courseId, unitId, stage))
    fun isRemoved(courseId: String, unitId: String) = unitKey(courseId, unitId) in removed

    /** 还在计划里的单元（移出的不参与统计，但仍在 units 里占位）。 */
    fun activeUnits(): List<String> = units.filterNot { it in removed }

    /** 这一项在 [date] 当天是否被跳过。 */
    fun isSkippedOn(courseId: String, unitId: String, stage: Int, date: LocalDate): Boolean =
        isSkippedOn(taskKey(courseId, unitId, stage), date)

    fun isSkippedOn(key: String, date: LocalDate): Boolean {
        val s = skipped[key] ?: return false
        if (!s.on) return false
        val day = runCatching {
            java.time.Instant.ofEpochMilli(s.at).atZone(java.time.ZoneId.systemDefault()).toLocalDate()
        }.getOrNull()
        return day == date
    }

    /** [date] 当天被跳过的任务 key；列表要把它们留着（灰掉）才有机会撤销。 */
    fun skippedKeysOn(date: LocalDate): List<String> = skipped.keys.filter { isSkippedOn(it, date) }

    /** 只数「当前计划里还在的任务」；课程被删或轮次缩短后，历史记录仍留在 [done]，但不参与进度条。 */
    fun doneCount() = done.keys.count { key ->
        val parts = key.split('|')
        if (parts.size < 3) return@count false
        val stage = parts.last().toIntOrNull() ?: return@count false
        stage <= intervals.size && units.any { key.startsWith("$it|") && it !in removed }
    }
    fun historyDoneCount() = (done.size - doneCount()).coerceAtLeast(0)
    fun totalTasks() = activeUnits().size * (1 + intervals.size)

    /**
     * 只改参数、不动进度：已完成记录按「课程|单元|第几次」存，与日期无关，
     * 换节奏后依然有效。缩短复习轮次也不删除超出部分 —— 统计不能因为调计划而丢，
     * 只是不再计入当前进度条（见 [doneCount]）。
     */
    fun withParams(dailyNew: Int, maxDaily: Int, intervals: List<Int>): Plan {
        return copy(
            dailyNew = dailyNew.coerceAtLeast(1),
            maxDaily = maxDaily.coerceAtLeast(dailyNew.coerceAtLeast(1)),
            intervals = intervals,
            // 参数变了，旧快照失效，下一次进入当天重新生成。
            todayDate = "",
            todayTaskKeys = emptyList()
        )
    }
}

data class StoreState(
    val settings: Settings = Settings(),
    val favorites: List<Ref> = emptyList(),
    val playlists: List<Playlist> = emptyList(),
    val daily: Map<String, Long> = emptyMap(),   // yyyy-MM-dd -> 秒（本机贡献）
    val lastUnitId: String? = null,
    val lastCourseId: String? = null,
    val lastSeg: Int = 0,
    /** 上次播放 / 切句的时间；跨端同步时用它判断「谁更新」。 */
    val lastAt: Long = 0L,
    /**
     * 上次播放位置的毫秒数，与 [lastCourseId] / [lastUnitId] 同属一条锚点。
     * -1 = 未知（旧版状态文件没有这个字段）：同步时不上报 posMs，避免把另一端的
     * 秒级位置抹成 0；0 是「从头开始」，代表一次真实的位置上报。
     */
    val lastPosMs: Long = -1L,
    val completed: Set<String> = emptySet(),     // "课程 id|单元 id"
    /** 完成时间戳。完成记录本身取并集，时间只用于展示与同步参考。 */
    val completedAt: Map<String, Long> = emptyMap(),
    /** 收藏 / 播单的增删时间（key 见 [MarkKey]），用于跨端 LWW 与删除墓碑。 */
    val marks: Map<String, Long> = emptyMap(),
    /** 其他设备同步过来的每日时长；展示时与 [daily] 相加，上传时只传本机。 */
    val remoteDaily: Map<String, Long> = emptyMap(),
    val plan: Plan? = null,
    /** 播单进度：scope（pl:<播单id>）-> "courseId|unitId" -> 句索引。不进 ProgressSync。 */
    val playlistProgress: Map<String, Map<String, Int>> = emptyMap(),
    /**
     * 每个播单 / 教材列表上次播放到的那一条：scope（pl:<播单id>）-> "courseId|unitId"。
     * 从列表点「播放」时据此定位到第几条，再叠加 [playlistProgress] 的句级位置续播；
     * 不进 ProgressSync（本机列表游标，跨端同步位置走 learn 锚点）。
     */
    val playlistLastRef: Map<String, String> = emptyMap(),
    /** 最近播放历史：按最后播放时间倒序，同一课只留一条，最多 200 条。 */
    val history: List<HistoryEntry> = emptyList(),
    /** 从「最近播放」隐藏掉的 "courseId|unitId"，不删学习记录。 */
    val recentHidden: Set<String> = emptySet(),
    /** 意见反馈：draft | pending | sent | read | resolved，最多 200 条。 */
    val feedbacks: List<Feedback> = emptyList(),
    /** 播放队列落盘（杀进程后还在，但不自动起播）。 */
    val queueRefs: List<Ref> = emptyList(),
    val queueStages: List<Int> = emptyList(),
    val queuePos: Int = -1,
    val queueLabel: String = "",
    val queueScope: String = "learn"
)

data class HistoryEntry(val courseId: String, val unitId: String, val at: Long)

data class Feedback(
    val id: String,              // "fb-<epochMillis>"
    val text: String,
    val contact: String = "",
    val withDiag: Boolean = true,
    val status: String = "draft", // draft | pending | sent | read | resolved
    val createdAt: Long = 0L,
    val updatedAt: Long = 0L,
    val reply: String = ""
)

/** 播单 id -> 进度 scope。已经带 pl: 前缀的直接用。 */
internal fun playlistScope(id: String): String = if (id.startsWith("pl:")) id else "pl:$id"

internal fun readPlaylistProgress(o: JSONObject): Map<String, Map<String, Int>> {
    val out = LinkedHashMap<String, Map<String, Int>>()
    o.optJSONObject("playlistProgress")?.let { root ->
        root.keys().forEach { scope ->
            val inner = LinkedHashMap<String, Int>()
            root.optJSONObject(scope)?.let { m ->
                m.keys().forEach { k -> inner[k] = m.optInt(k, 0).coerceAtLeast(0) }
            }
            out[scope] = inner
        }
    }
    return out
}

internal fun writePlaylistProgress(o: JSONObject, v: Map<String, Map<String, Int>>) {
    val root = JSONObject()
    v.forEach { (scope, m) ->
        val inner = JSONObject()
        m.forEach { (k, seg) -> inner.put(k, seg) }
        root.put(scope, inner)
    }
    o.put("playlistProgress", root)
}

internal fun readPlaylistLastRef(o: JSONObject): Map<String, String> {
    val out = LinkedHashMap<String, String>()
    o.optJSONObject("playlistLastRef")?.let { root ->
        root.keys().forEach { scope ->
            val ref = root.optString(scope, "")
            if (ref.isNotBlank()) out[scope] = ref
        }
    }
    return out
}

internal fun writePlaylistLastRef(o: JSONObject, v: Map<String, String>) {
    val root = JSONObject()
    v.forEach { (scope, ref) -> root.put(scope, ref) }
    o.put("playlistLastRef", root)
}

/**
 * 读取最近播放范围与自定义天数。旧数据没有 recentCustomDays 时：
 * 当前范围若是数字档就沿用它，否则用默认 7 天。
 */
internal fun readRecentRangeSettings(s: JSONObject?): Pair<String, Int> {
    val range = Settings.normalizeRecentRange(s?.optString("recentRange", "today"))
    val fallback = s?.optInt("recentCustomDays", Settings.RECENT_CUSTOM_DAYS_DEFAULT)
        ?: Settings.RECENT_CUSTOM_DAYS_DEFAULT
    val days = range.toIntOrNull() ?: fallback
    return range to Settings.normalizeRecentCustomDays(days)
}

internal fun writeRecentRangeSettings(o: JSONObject, settings: Settings) {
    o.put("recentRange", settings.recentRange)
    o.put("recentCustomDays", settings.recentCustomDays)
}

internal fun readHistory(o: JSONObject): List<HistoryEntry> {
    val out = mutableListOf<HistoryEntry>()
    o.optJSONArray("history")?.let { a ->
        for (i in 0 until a.length()) {
            val x = a.optJSONObject(i) ?: continue
            val cid = x.optString("courseId", "")
            val uid = x.optString("unitId", "")
            if (cid.isBlank() || uid.isBlank()) continue
            out += HistoryEntry(cid, uid, x.optLong("at", 0L))
        }
    }
    // 同课去重保留最近一次，整体按时间倒序，与 touchHistory 的写入顺序一致。
    return out.groupBy { it.courseId to it.unitId }.values
        .mapNotNull { group -> group.maxByOrNull { it.at } }
        .sortedByDescending { it.at }
        .take(200)
}

internal fun writeHistory(o: JSONObject, v: List<HistoryEntry>) {
    val a = JSONArray()
    v.forEach { h ->
        a.put(JSONObject().put("courseId", h.courseId).put("unitId", h.unitId).put("at", h.at))
    }
    o.put("history", a)
}

internal fun touchHistoryEntry(
    history: List<HistoryEntry>,
    courseId: String,
    unitId: String,
    now: Long
): List<HistoryEntry> {
    if (courseId.isBlank() || unitId.isBlank()) return history
    val rest = history.filterNot { it.courseId == courseId && it.unitId == unitId }
    return (listOf(HistoryEntry(courseId, unitId, now)) + rest).take(200)
}

/** 再次播放时把该课放回最近播放顶部，同时撤销此前的隐藏/清空。 */
internal fun touchRecent(
    history: List<HistoryEntry>,
    hidden: Set<String>,
    courseId: String,
    unitId: String,
    now: Long
): Pair<List<HistoryEntry>, Set<String>> {
    if (courseId.isBlank() || unitId.isBlank()) return history to hidden
    return touchHistoryEntry(history, courseId, unitId, now) to (hidden - "$courseId|$unitId")
}

internal fun readRecentHidden(o: JSONObject): Set<String> {
    val out = LinkedHashSet<String>()
    o.optJSONArray("recentHidden")?.let { a ->
        for (i in 0 until a.length()) {
            val k = a.optString(i, "") ?: ""
            if (k.isNotBlank()) out += k
        }
    }
    return out
}

internal fun writeRecentHidden(o: JSONObject, v: Set<String>) {
    o.put("recentHidden", JSONArray().also { a -> v.forEach { a.put(it) } })
}

internal fun readFeedbacks(o: JSONObject): List<Feedback> {
    val out = mutableListOf<Feedback>()
    o.optJSONArray("feedbacks")?.let { a ->
        for (i in 0 until a.length()) {
            val x = a.optJSONObject(i) ?: continue
            val id = x.optString("id", "")
            if (id.isBlank()) continue
            out += Feedback(
                id = id,
                text = x.optString("text", ""),
                contact = x.optString("contact", ""),
                withDiag = x.optBoolean("withDiag", true),
                status = x.optString("status", "draft").ifBlank { "draft" },
                createdAt = x.optLong("createdAt", 0L),
                updatedAt = x.optLong("updatedAt", 0L),
                reply = x.optString("reply", "")
            )
        }
    }
    return out.takeLast(200)
}

internal fun writeFeedbacks(o: JSONObject, v: List<Feedback>) {
    val a = JSONArray()
    v.forEach { f ->
        a.put(
            JSONObject()
                .put("id", f.id)
                .put("text", f.text)
                .put("contact", f.contact)
                .put("withDiag", f.withDiag)
                .put("status", f.status)
                .put("createdAt", f.createdAt)
                .put("updatedAt", f.updatedAt)
                .put("reply", f.reply)
        )
    }
    o.put("feedbacks", a)
}

internal fun upsertFeedback(list: List<Feedback>, f: Feedback, now: Long): List<Feedback> {
    if (f.id.isBlank()) return list
    val item = f.copy(
        createdAt = if (f.createdAt == 0L) now else f.createdAt,
        updatedAt = if (f.updatedAt == 0L) now else f.updatedAt
    )
    return (list.filterNot { it.id == item.id } + item).takeLast(200)
}

internal fun refFromJson(o: JSONObject, fallbackCourse: String): Ref {
    val c = o.optString("c", "")
    return Ref(o.optString("u", ""), o.optInt("s", -1), c.ifBlank { fallbackCourse })
}

internal fun refToJson(r: Ref): JSONObject = JSONObject()
    .put("u", r.unitId)
    .put("s", r.seg)
    .put("c", r.courseId)

internal fun readQueueRefs(o: JSONObject): List<Ref> {
    val out = mutableListOf<Ref>()
    o.optJSONArray("queueRefs")?.let { a ->
        for (i in 0 until a.length()) {
            a.optJSONObject(i)?.let { out += refFromJson(it, "") }
        }
    }
    return out
}

internal fun writeQueueRefs(o: JSONObject, v: List<Ref>) {
    o.put("queueRefs", JSONArray().also { a -> v.forEach { a.put(refToJson(it)) } })
}

internal fun readQueueStages(o: JSONObject): List<Int> {
    val out = mutableListOf<Int>()
    o.optJSONArray("queueStages")?.let { a ->
        for (i in 0 until a.length()) out += a.optInt(i, -1)
    }
    return out
}

internal fun writeQueueStages(o: JSONObject, v: List<Int>) {
    o.put("queueStages", JSONArray().also { a -> v.forEach { a.put(it) } })
}

/** 收藏 / 播单的标记 key：增删都写同一个表，删除时留墓碑，跨端不会「复活」。 */
object MarkKey {
    fun ref(r: Ref) = "${r.courseId}|${r.unitId}|${r.seg}"
    fun fav(r: Ref) = "fav|${ref(r)}"
    fun playlist(id: String) = "pl|$id"
    fun playlistRef(id: String, r: Ref) = "plref|$id|${ref(r)}"
}

/** UI 侧只读判断：completed 里存的是 "课程 id|单元 id"，避免多门课的 u001 互相污染。 */
fun StoreState.isCompleted(courseId: String, unitId: String): Boolean =
    completed.contains("$courseId|$unitId")

fun StoreState.completedCount(courseId: String): Int = completed.count { it.startsWith("$courseId|") }

/** 本机 + 其他设备的每日时长，只用于展示。 */
fun StoreState.mergedDaily(): Map<String, Long> {
    if (remoteDaily.isEmpty()) return daily
    val out = daily.toMutableMap()
    remoteDaily.forEach { (k, v) -> out[k] = (out[k] ?: 0L) + v }
    return out
}

class Store(ctx: Context) {
    private val file = File(ctx.applicationContext.filesDir, "lingua-state.json")
    private val _state = MutableStateFlow(read())
    val state: StateFlow<StoreState> = _state

    private fun read(): StoreState = try {
        if (!file.exists()) StoreState() else parse(file.readText())
    } catch (e: Exception) {
        StoreState()
    }

    private fun parse(text: String): StoreState {
        val o = JSONObject(text)
        val s = o.optJSONObject("settings")
        // 旧版本默认开启截屏保护；升级后统一放开一次，用户可在设置里重新打开
        val secureMigrated = s?.optBoolean("secureMigrated", false) ?: false
        val (recentRange, recentCustomDays) = readRecentRangeSettings(s)
        val settings = Settings(
            skipMode = Settings.normalizeSkipMode(s?.optString("skipMode", "sentence")),
            displayMode = s?.optString("displayMode", "full") ?: "full",
            btSwap = s?.optBoolean("btSwap", true) ?: true,
            btPause = s?.optBoolean("btPause", true) ?: true,
            sentenceMode = s?.optBoolean("sentenceMode", false) ?: false,
            variant = s?.optString("variant", "new") ?: "new",
            goalMinutes = s?.optInt("goalMinutes", 15) ?: 15,
            speed = (s?.optDouble("speed", 1.0) ?: 1.0).toFloat().coerceIn(0.25f, 3.0f),
            loopMode = Settings.normalizeLoopMode(s?.optString("loopMode", "off")),
            sentenceRepeat = (s?.optInt("sentenceRepeat", 0) ?: 0).coerceIn(0, 20),
            subtitleId = s?.optString("subtitleId", "") ?: "",
            subGranularity = Settings.normalizeGranularity(s?.optString("subGranularity")),
            preciseSubtitleTime = s?.optBoolean("preciseSubtitleTime", false) ?: false,
            subtitleOffsetMs = SubtitleOffset.clamp(s?.optInt("subtitleOffsetMs", 0) ?: 0),
            secureScreen = (s?.optBoolean("secureScreen", true) ?: true) && secureMigrated,
            activeCourseId = s?.optString("activeCourseId", "nce1") ?: "nce1",
            hiddenBuiltIn = s?.optBoolean("hiddenBuiltIn", false) ?: false,
            lanHost = s?.optString("lanHost", "") ?: "",
            lanPort = s?.optInt("lanPort", 31366) ?: 31366,
            recentRange = recentRange,
            recentCustomDays = recentCustomDays,
            subtitleDisplay = Settings.normalizeSubtitleDisplay(s?.optString("subtitleDisplay", "both"))
        )

        // 旧版本引用里没有课程 id，统一按当时的当前课程补齐
        val fallbackCourse = settings.activeCourseId
        val favs = mutableListOf<Ref>()
        o.optJSONArray("favorites")?.let { a ->
            for (i in 0 until a.length()) a.optJSONObject(i)?.let { favs += refFrom(it, fallbackCourse) }
        }

        val lists = mutableListOf<Playlist>()
        o.optJSONArray("playlists")?.let { a ->
            for (i in 0 until a.length()) {
                val p = a.optJSONObject(i) ?: continue
                val refs = mutableListOf<Ref>()
                p.optJSONArray("refs")?.let { ra ->
                    for (j in 0 until ra.length()) {
                        ra.optJSONObject(j)?.let { refs += refFrom(it, fallbackCourse) }
                    }
                }
                lists += Playlist(p.optString("id"), p.optString("name"), refs)
            }
        }

        val daily = mutableMapOf<String, Long>()
        o.optJSONObject("daily")?.let { d ->
            d.keys().forEach { k -> daily[k] = d.optLong(k, 0L) }
        }

        // 旧版本只把 unitId 记进 completed，这里按当前课程 id 补齐前缀
        val done = mutableSetOf<String>()
        o.optJSONArray("completed")?.let { a ->
            for (i in 0 until a.length()) {
                val v = a.optString(i) ?: continue
                if (v.isBlank()) continue
                done += if (v.contains('|')) v else "${settings.activeCourseId}|$v"
            }
        }

        val completedAt = mutableMapOf<String, Long>()
        o.optJSONObject("completedAt")?.let { d ->
            d.keys().forEach { k -> completedAt[k] = d.optLong(k, 0L) }
        }

        val marks = mutableMapOf<String, Long>()
        o.optJSONObject("marks")?.let { d ->
            d.keys().forEach { k -> marks[k] = d.optLong(k, 0L) }
        }

        val remoteDaily = mutableMapOf<String, Long>()
        o.optJSONObject("remoteDaily")?.let { d ->
            d.keys().forEach { k -> remoteDaily[k] = d.optLong(k, 0L) }
        }

        return StoreState(
            settings = settings,
            favorites = favs,
            playlists = lists,
            daily = daily,
            lastUnitId = if (o.isNull("lastUnitId")) null else o.optString("lastUnitId"),
            lastCourseId = if (o.isNull("lastCourseId")) null else o.optString("lastCourseId"),
            lastSeg = o.optInt("lastSeg", 0),
            lastAt = o.optLong("lastAt", 0L),
            lastPosMs = if (o.has("lastPosMs")) o.optLong("lastPosMs", -1L) else -1L,
            completed = done,
            completedAt = completedAt,
            marks = marks,
            remoteDaily = remoteDaily,
            plan = o.optJSONObject("plan")?.let { planFrom(it) },
            playlistProgress = readPlaylistProgress(o),
            playlistLastRef = readPlaylistLastRef(o),
            history = readHistory(o),
            recentHidden = readRecentHidden(o),
            feedbacks = readFeedbacks(o),
            queueRefs = readQueueRefs(o),
            queueStages = readQueueStages(o),
            queuePos = o.optInt("queuePos", -1),
            queueLabel = o.optString("queueLabel", ""),
            queueScope = o.optString("queueScope", "learn").ifBlank { "learn" }
        )
    }

    private fun refFrom(o: JSONObject, fallbackCourse: String): Ref = refFromJson(o, fallbackCourse)

    private fun refJson(r: Ref): JSONObject = refToJson(r)

    private fun planFrom(o: JSONObject): Plan {
        val intervals = mutableListOf<Int>()
        o.optJSONArray("intervals")?.let { a ->
            for (i in 0 until a.length()) {
                val v = a.optInt(i, 0)
                if (v > 0) intervals += v
            }
        }
        val units = mutableListOf<String>()
        o.optJSONArray("units")?.let { a ->
            for (i in 0 until a.length()) a.optString(i)?.takeIf { it.isNotBlank() }?.let { units += it }
        }
        val done = mutableMapOf<String, Long>()
        o.optJSONObject("done")?.let { d ->
            d.keys().forEach { k -> done[k] = d.optLong(k, 0L) }
        }
        val removed = mutableSetOf<String>()
        o.optJSONArray("removed")?.let { a ->
            for (i in 0 until a.length()) {
                a.optString(i)?.takeIf { it.isNotBlank() }?.let { removed += it }
            }
        }
        val skipped = mutableMapOf<String, Skipped>()
        o.optJSONObject("skipped")?.let { d ->
            d.keys().forEach { k ->
                val v = d.optJSONObject(k) ?: return@forEach
                skipped[k] = Skipped(v.optLong("at", 0L), v.optBoolean("on", true))
            }
        }
        return Plan(
            startDate = o.optString("startDate", LocalDate.now().toString()),
            dailyNew = o.optInt("dailyNew", 3).coerceIn(1, 20),
            intervals = if (intervals.isEmpty()) listOf(1, 2, 4, 7, 15) else intervals.sorted(),
            maxDaily = o.optInt("maxDaily", 12).coerceIn(1, 60),
            units = units,
            done = done,
            removed = removed,
            skipped = skipped,
            createdAt = o.optLong("createdAt", 0L),
            updatedAt = o.optLong("updatedAt", 0L),
            todayDate = o.optString("todayDate", ""),
            todayTaskKeys = mutableListOf<String>().also { a ->
                o.optJSONArray("todayTaskKeys")?.let { arr ->
                    for (i in 0 until arr.length()) {
                        arr.optString(i)?.takeIf { it.isNotBlank() }?.let { a += it }
                    }
                }
            }
        )
    }

    private fun planJson(p: Plan): JSONObject = JSONObject()
        .put("startDate", p.startDate)
        .put("dailyNew", p.dailyNew)
        .put("intervals", JSONArray().also { a -> p.intervals.forEach { a.put(it) } })
        .put("maxDaily", p.maxDaily)
        .put("units", JSONArray().also { a -> p.units.forEach { a.put(it) } })
        .put("removed", JSONArray().also { a -> p.removed.forEach { a.put(it) } })
        .put("done", JSONObject().also { d -> p.done.forEach { (k, v) -> d.put(k, v) } })
        .put(
            "skipped",
            JSONObject().also { d ->
                p.skipped.forEach { (k, v) -> d.put(k, JSONObject().put("at", v.at).put("on", v.on)) }
            }
        )
        .put("createdAt", p.createdAt)
        .put("updatedAt", p.updatedAt)
        .put("todayDate", p.todayDate)
        .put("todayTaskKeys", JSONArray().also { a -> p.todayTaskKeys.forEach { a.put(it) } })

    private fun StoreState.toJson(): JSONObject {
        val o = JSONObject()
        o.put(
            "settings", JSONObject()
                .put("skipMode", settings.skipMode)
                .put("displayMode", settings.displayMode)
                .put("btSwap", settings.btSwap)
                .put("btPause", settings.btPause)
                .put("sentenceMode", settings.sentenceMode)
                .put("variant", settings.variant)
                .put("goalMinutes", settings.goalMinutes)
                .put("speed", settings.speed.toDouble())
                .put("loopMode", settings.loopMode)
                .put("sentenceRepeat", settings.sentenceRepeat)
                .put("subtitleId", settings.subtitleId)
                .put("subGranularity", settings.subGranularity)
                .put("preciseSubtitleTime", settings.preciseSubtitleTime)
                .put("subtitleOffsetMs", settings.subtitleOffsetMs)
                .put("secureScreen", settings.secureScreen)
                .put("secureMigrated", true)
                .put("activeCourseId", settings.activeCourseId)
                .put("hiddenBuiltIn", settings.hiddenBuiltIn)
                .put("lanHost", settings.lanHost)
                .put("lanPort", settings.lanPort)
                .put("subtitleDisplay", settings.subtitleDisplay)
        ).also { writeRecentRangeSettings(it, settings) }
        o.put("favorites", JSONArray().also { a -> favorites.forEach { a.put(refJson(it)) } })

        val lists = JSONArray()
        playlists.forEach { p ->
            val refs = JSONArray().also { a -> p.refs.forEach { a.put(refJson(it)) } }
            lists.put(JSONObject().put("id", p.id).put("name", p.name).put("refs", refs))
        }
        o.put("playlists", lists)

        o.put("daily", JSONObject().also { d -> daily.forEach { (k, v) -> d.put(k, v) } })
        o.put("lastUnitId", lastUnitId ?: JSONObject.NULL)
        o.put("lastCourseId", lastCourseId ?: JSONObject.NULL)
        o.put("lastSeg", lastSeg)
        o.put("lastAt", lastAt)
        o.put("lastPosMs", lastPosMs)
        o.put("completed", JSONArray().also { a -> completed.forEach { a.put(it) } })
        o.put("completedAt", JSONObject().also { d -> completedAt.forEach { (k, v) -> d.put(k, v) } })
        o.put("marks", JSONObject().also { d -> marks.forEach { (k, v) -> d.put(k, v) } })
        o.put("remoteDaily", JSONObject().also { d -> remoteDaily.forEach { (k, v) -> d.put(k, v) } })
        o.put("plan", plan?.let { planJson(it) } ?: JSONObject.NULL)
        writePlaylistProgress(o, playlistProgress)
        writePlaylistLastRef(o, playlistLastRef)
        writeHistory(o, history)
        writeRecentHidden(o, recentHidden)
        writeFeedbacks(o, feedbacks)
        writeQueueRefs(o, queueRefs)
        writeQueueStages(o, queueStages)
        o.put("queuePos", queuePos)
        o.put("queueLabel", queueLabel)
        o.put("queueScope", queueScope)
        return o
    }

    private fun commit(s: StoreState) {
        _state.value = s
        try {
            // 先写临时文件再整体替换，避免写一半被杀导致整个状态文件损坏。
            val tmp = File(file.path + ".tmp")
            tmp.writeText(s.toJson().toString())
            try {
                Files.move(
                    tmp.toPath(),
                    file.toPath(),
                    StandardCopyOption.REPLACE_EXISTING,
                    StandardCopyOption.ATOMIC_MOVE
                )
            } catch (e: AtomicMoveNotSupportedException) {
                Files.move(tmp.toPath(), file.toPath(), StandardCopyOption.REPLACE_EXISTING)
            }
        } catch (e: Exception) {
            // 只影响持久化，不打断播放
        }
    }

    fun mutate(fn: (StoreState) -> StoreState) {
        synchronized(this) { commit(fn(_state.value)) }
    }

    /** 按服务端 unitAliases 迁移本地所有以单元 id 为键的记录（幂等）。 */
    fun applyUnitAliases(aliases: Map<String, Map<String, String>>) {
        if (aliases.isEmpty()) return
        synchronized(this) {
            val current = _state.value
            val next = UnitAliases.applyToState(current, aliases)
            if (next != current) commit(next)
        }
    }

    fun setSettings(s: Settings) = mutate {
        val goalChanged = s.goalMinutes != it.settings.goalMinutes
        it.copy(
            settings = s,
            marks = if (goalChanged) {
                it.marks + ("goal" to System.currentTimeMillis())
            } else {
                it.marks
            }
        )
    }

    fun setActiveCourse(id: String) = mutate {
        it.copy(settings = it.settings.copy(activeCourseId = id))
    }

    fun activeCourseId(): String = _state.value.settings.activeCourseId

    /**
     * 引用与进度该记在哪门课上：优先「正在播放的课程包」，
     * 而不是教材库「正在翻」的那本 —— 否则一边放 NCE、一边翻别的书，
     * 收藏会被记到翻的那本上。
     */
    fun playingCourseId(): String =
        CourseHolder.course.id.ifBlank { _state.value.settings.activeCourseId }

    /** 兼容旧调用：把空 courseId 的引用补成当前播放的课程。 */
    fun norm(r: Ref): Ref =
        if (r.courseId.isNotBlank()) r else r.copy(courseId = playingCourseId())

    fun ref(unitId: String, seg: Int, courseId: String? = null): Ref =
        Ref(unitId, seg, courseId ?: playingCourseId())

    fun isFavorite(r: Ref) = _state.value.favorites.contains(norm(r))

    fun toggleFavorite(r: Ref) = mutate { st ->
        val target = if (r.courseId.isNotBlank()) r else r.copy(courseId = playingCourseId())
        val now = System.currentTimeMillis()
        val key = MarkKey.fav(target)
        if (st.favorites.contains(target)) {
            st.copy(
                favorites = st.favorites - target,
                marks = st.marks + (key to now)
            )
        } else {
            st.copy(
                favorites = st.favorites + target,
                marks = st.marks + (key to now)
            )
        }
    }

    fun createPlaylist(name: String): String {
        val id = "pl-${System.currentTimeMillis()}"
        mutate {
            it.copy(
                playlists = it.playlists + Playlist(id, name, emptyList()),
                marks = it.marks + (MarkKey.playlist(id) to System.currentTimeMillis())
            )
        }
        return id
    }

    fun deletePlaylist(id: String) = mutate {
        it.copy(
            playlists = it.playlists.filterNot { p -> p.id == id },
            marks = it.marks + (MarkKey.playlist(id) to System.currentTimeMillis()),
            playlistProgress = it.playlistProgress - playlistScope(id),
            playlistLastRef = it.playlistLastRef - playlistScope(id)
        )
    }

    /**
     * 课程包被删除后只清理「引用」，不删学习统计：
     * 收藏、播单条目、上次播放位置会被清掉（否则留下点了没反应的失效项），
     * 但 [StoreState.completed]、[StoreState.completedAt]、[Plan.done] 全部保留，
     * 以后重新导入同一个课程包，已学记录会自动恢复。
     */
    fun purgeCourse(courseId: String) {
        if (courseId.isBlank()) return
        mutate { st ->
            val plan = st.plan
            val newPlan = if (plan != null) {
                val kept = plan.units.filterNot { it.substringBefore('|') == courseId }
                if (kept.size == plan.units.size) plan else plan.copy(units = kept)
            } else {
                null
            }
            val removedFavs = st.favorites.filter { it.courseId == courseId }
            val now = System.currentTimeMillis()
            st.copy(
                favorites = st.favorites.filterNot { it.courseId == courseId },
                playlists = st.playlists.map { p ->
                    p.copy(refs = p.refs.filterNot { it.courseId == courseId })
                },
                // 完成记录保留：资源可以删，学过的事实不能丢
                plan = newPlan,
                lastCourseId = st.lastCourseId?.takeIf { it != courseId },
                lastUnitId = if (st.lastCourseId == courseId) null else st.lastUnitId,
                marks = st.marks + removedFavs.associate { MarkKey.fav(it) to now },
                playlistProgress = st.playlistProgress.mapValues { (_, m) ->
                    m.filterKeys { k -> !k.startsWith("$courseId|") }
                },
                // 列表游标指向被删课程的条目也要清掉，否则下次点播找不到该项
                playlistLastRef = st.playlistLastRef.filterValues { !it.startsWith("$courseId|") },
                history = st.history.filterNot { it.courseId == courseId },
                recentHidden = st.recentHidden.filterNot { it.startsWith("$courseId|") }.toSet()
            )
        }
    }

    fun addToPlaylist(id: String, r: Ref) = mutate { st ->
        val target = norm(r)
        st.copy(
            playlists = st.playlists.map { p ->
                if (p.id == id && !p.refs.contains(target)) p.copy(refs = p.refs + target) else p
            },
            marks = st.marks + (MarkKey.playlistRef(id, target) to System.currentTimeMillis())
        )
    }

    fun removeFromPlaylist(id: String, r: Ref) = mutate { st ->
        val target = norm(r)
        st.copy(
            playlists = st.playlists.map { p ->
                if (p.id == id) p.copy(refs = p.refs - target) else p
            },
            marks = st.marks + (MarkKey.playlistRef(id, target) to System.currentTimeMillis())
        )
    }

    fun addSeconds(seconds: Long) = mutate {
        if (seconds <= 0) return@mutate it
        val key = LocalDate.now().toString()
        it.copy(daily = it.daily + (key to (it.daily[key] ?: 0L) + seconds))
    }

    /**
     * 记录续播锚点。[posMs] 为 null 表示调用方不知道毫秒位置（例如只调了切句），
     * 这时保留上一次已知的值；显式传 0 表示「从头开始」，会作为一次真实位置上报。
     */
    fun setLast(unitId: String, seg: Int, courseId: String? = null, posMs: Long? = null) = mutate {
        val sameUnit = it.lastUnitId == unitId && it.lastCourseId == (courseId ?: playingCourseId())
        it.copy(
            lastUnitId = unitId,
            lastSeg = seg,
            lastCourseId = courseId ?: playingCourseId(),
            lastAt = System.currentTimeMillis(),
            lastPosMs = when {
                posMs != null -> posMs.coerceAtLeast(0L)
                sameUnit -> it.lastPosMs
                else -> -1L
            }
        )
    }

    // ---------- 播单进度 / 最近播放 / 反馈 / 队列落盘 ----------

    fun setPlaylistProgress(playlistId: String, courseId: String, unitId: String, seg: Int) = mutate { st ->
        val scope = playlistScope(playlistId)
        val m = st.playlistProgress[scope].orEmpty() + ("$courseId|$unitId" to seg.coerceAtLeast(0))
        st.copy(playlistProgress = st.playlistProgress + (scope to m))
    }

    fun playlistProgress(playlistId: String, courseId: String, unitId: String): Int =
        _state.value.playlistProgress[playlistScope(playlistId)]?.get("$courseId|$unitId") ?: 0

    fun clearPlaylistProgress(playlistId: String) = mutate { st ->
        st.copy(playlistProgress = st.playlistProgress - playlistScope(playlistId))
    }

    /** 记住某个播单 / 教材列表上次播到的那一条，供下次从列表点播时续播。 */
    fun setPlaylistLastRef(playlistId: String, courseId: String, unitId: String) = mutate { st ->
        if (unitId.isBlank()) return@mutate st
        val scope = playlistScope(playlistId)
        val key = "$courseId|$unitId"
        if (st.playlistLastRef[scope] == key) return@mutate st
        st.copy(playlistLastRef = st.playlistLastRef + (scope to key))
    }

    fun playlistLastRef(playlistId: String): String? =
        _state.value.playlistLastRef[playlistScope(playlistId)]

    fun clearPlaylistLastRef(playlistId: String) = mutate { st ->
        st.copy(playlistLastRef = st.playlistLastRef - playlistScope(playlistId))
    }

    fun touchHistory(courseId: String, unitId: String) = mutate { st ->
        val (history, hidden) = touchRecent(
            st.history, st.recentHidden, courseId, unitId, System.currentTimeMillis()
        )
        st.copy(history = history, recentHidden = hidden)
    }

    fun hideFromRecent(key: String) = mutate { st ->
        if (key.isBlank()) st else st.copy(recentHidden = st.recentHidden + key)
    }

    fun unhideFromRecent(key: String) = mutate { st ->
        st.copy(recentHidden = st.recentHidden - key)
    }

    /** 撤销「隐藏 / 清空最近播放」：整体恢复上一份快照。 */
    fun restoreRecentHidden(keys: Set<String>) = mutate { st ->
        st.copy(recentHidden = keys)
    }

    /** 清空最近播放：只隐藏当前历史里的条目，学习记录不动。 */
    fun clearRecent() = mutate { st ->
        st.copy(recentHidden = st.recentHidden + st.history.map { "${it.courseId}|${it.unitId}" }.toSet())
    }

    fun saveFeedback(f: Feedback) = mutate { st ->
        st.copy(feedbacks = upsertFeedback(st.feedbacks, f, System.currentTimeMillis()))
    }

    fun deleteFeedback(id: String) = mutate { st ->
        st.copy(feedbacks = st.feedbacks.filterNot { it.id == id })
    }

    fun saveQueue(refs: List<Ref>, stages: List<Int>, pos: Int, label: String, scope: String) = mutate { st ->
        st.copy(
            queueRefs = refs,
            queueStages = stages,
            queuePos = pos,
            queueLabel = label,
            queueScope = scope.ifBlank { "learn" }
        )
    }

    /** 与播放服务的 clearQueue 区分：只清持久化队列，用于停播 / 换队列。 */
    fun clearQueueState() = mutate { st ->
        st.copy(
            queueRefs = emptyList(),
            queueStages = emptyList(),
            queuePos = -1,
            queueLabel = "",
            queueScope = "learn"
        )
    }

    fun unitKey(courseId: String, unitId: String) = "$courseId|$unitId"

    fun markCompleted(courseId: String, unitId: String) = mutate {
        val key = unitKey(courseId, unitId)
        if (it.completed.contains(key)) return@mutate it
        it.copy(
            completed = it.completed + key,
            completedAt = it.completedAt + (key to System.currentTimeMillis())
        )
    }

    fun isCompleted(courseId: String, unitId: String) =
        _state.value.completed.contains(unitKey(courseId, unitId))

    fun completedCount(courseId: String) =
        _state.value.completed.count { it.startsWith("$courseId|") }

    fun todaySeconds(): Long = _state.value.mergedDaily()[LocalDate.now().toString()] ?: 0L

    /** 本机 + 其他设备的总学习时长（秒）。 */
    fun totalSeconds(): Long = _state.value.mergedDaily().values.sum()

    // ---------- 学习计划 ----------

    /**
     * 当天第一次进入时固定今日清单。已生成后即使 done 变化或重启也不重排，
     * 只有换一天或计划参数变更（withParams 会清快照）才重新生成。
     */
    fun ensureTodayPlan(today: LocalDate = LocalDate.now()) {
        val current = _state.value.plan ?: return
        if (current.todayDate == today.toString() && current.todayTaskKeys.isNotEmpty()) return
        val keys = PlanEngine.stats(current, today).todayTasks.map {
            current.taskKey(it.courseId, it.unitId, it.stage)
        }
        mutate { st ->
            val plan = st.plan ?: return@mutate st
            if (plan.todayDate == today.toString() && plan.todayTaskKeys.isNotEmpty()) st
            else st.copy(
                plan = plan.copy(
                    todayDate = today.toString(),
                    todayTaskKeys = keys
                )
            )
        }
    }

    /** 提前学：假装过了一天，按当前进度把下一日课程滚动到今天并固定今日清单。 */
    fun advancePlanDay(today: LocalDate = LocalDate.now()) {
        val current = _state.value.plan ?: return
        savePlan(PlanEngine.rollToNextDay(current))
        ensureTodayPlan(today)
    }

    fun savePlan(plan: Plan) = mutate { st ->
        val now = System.currentTimeMillis()
        st.copy(
            plan = plan.copy(updatedAt = now),
            marks = st.marks + ("plan" to now)
        )
    }

    fun clearPlan() = mutate { st ->
        val now = System.currentTimeMillis()
        st.copy(plan = null, marks = st.marks + ("plan" to now))
    }

    fun completePlanTask(courseId: String, unitId: String, stage: Int) = mutate { st ->
        val p = st.plan ?: return@mutate st
        val key = p.taskKey(courseId, unitId, stage)
        if (p.done.containsKey(key)) return@mutate st
        val now = System.currentTimeMillis()
        st.copy(
            plan = p.copy(done = p.done + (key to now), updatedAt = now),
            marks = st.marks + ("plan" to now)
        )
    }

    fun undoPlanTask(courseId: String, unitId: String, stage: Int) = mutate { st ->
        val p = st.plan ?: return@mutate st
        val key = p.taskKey(courseId, unitId, stage)
        if (!p.done.containsKey(key)) return@mutate st
        val now = System.currentTimeMillis()
        st.copy(
            plan = p.copy(done = p.done - key, updatedAt = now),
            marks = st.marks + ("plan" to now)
        )
    }

    /**
     * 计划结构变了（加 / 删课程、移出单元）之后重建今天的固化清单。
     * 已完成的项继续留在清单里（列表里标「已学习」），新排进来的排在后面。
     */
    private fun rebuildToday(plan: Plan, today: LocalDate): Plan {
        val fresh = PlanEngine.stats(plan.copy(todayDate = "", todayTaskKeys = emptyList()), today)
        val doneKeys = plan.todayTaskKeys.filter { plan.done.containsKey(it) }
        val keys = (doneKeys + fresh.todayTasks.map { plan.taskKey(it.courseId, it.unitId, it.stage) })
            .distinct()
        return plan.copy(todayDate = today.toString(), todayTaskKeys = keys)
    }

    private fun mutatePlan(today: LocalDate, fn: (Plan) -> Plan) = mutate { st ->
        val p = st.plan ?: return@mutate st
        val now = System.currentTimeMillis()
        st.copy(
            plan = rebuildToday(fn(p), today).copy(updatedAt = now),
            marks = st.marks + ("plan" to now)
        )
    }

    /**
     * 加课程（插队）：新单元插到「第一个还没首学的单元」之前。
     * 已首学单元的日程与复习完全不动，还没首学的旧单元整体顺延。
     */
    fun addCourseToPlan(courseId: String, unitIds: List<String>, today: LocalDate = LocalDate.now()) {
        val fresh = unitIds.map { "$courseId|$it" }.filterNot { it in _state.value.plan?.units.orEmpty() }
        if (fresh.isEmpty()) return
        mutatePlan(today) { p ->
            val at = p.units.indexOfFirst { key ->
                val (cid, uid) = PlanEngine.splitKey(key) ?: return@indexOfFirst false
                !p.isDone(cid, uid, 0)
            }.let { if (it < 0) p.units.size else it }
            p.copy(
                units = p.units.take(at) + fresh + p.units.drop(at),
                removed = p.removed - fresh.toSet()
            )
        }
    }

    /** 移出一门课：不再排进日程，已学记录保留；之后可以恢复。 */
    fun removeCourseFromPlan(courseId: String, today: LocalDate = LocalDate.now()) =
        mutatePlan(today) { p ->
            val keys = p.units.filter { it.startsWith("$courseId|") }.toSet()
            p.copy(removed = p.removed + keys)
        }

    /** 恢复一门被移出的课：回到原来的位置，进度还在。 */
    fun restoreCourseToPlan(courseId: String, today: LocalDate = LocalDate.now()) =
        mutatePlan(today) { p -> p.copy(removed = p.removed.filterNot { it.startsWith("$courseId|") }.toSet()) }

    /** 不再学这一课（单元级移出）。 */
    fun removeUnitFromPlan(courseId: String, unitId: String, today: LocalDate = LocalDate.now()) =
        mutatePlan(today) { p -> p.copy(removed = p.removed + p.unitKey(courseId, unitId)) }

    /** 跳过今天：今天不播、不算完成、不算逾期；明天作为「补」项回来。 */
    fun skipPlanTask(courseId: String, unitId: String, stage: Int) = mutate { st ->
        val p = st.plan ?: return@mutate st
        val key = p.taskKey(courseId, unitId, stage)
        val now = System.currentTimeMillis()
        st.copy(
            plan = p.copy(skipped = p.skipped + (key to Skipped(now, true)), updatedAt = now),
            marks = st.marks + ("plan" to now)
        )
    }

    /** 撤销跳过：这一项立刻回到今天的清单。 */
    fun unskipPlanTask(courseId: String, unitId: String, stage: Int) = mutate { st ->
        val p = st.plan ?: return@mutate st
        val key = p.taskKey(courseId, unitId, stage)
        if (p.skipped[key]?.on != true) return@mutate st
        val now = System.currentTimeMillis()
        st.copy(
            plan = p.copy(skipped = p.skipped + (key to Skipped(now, false)), updatedAt = now),
            marks = st.marks + ("plan" to now)
        )
    }

    /** 连续天数（含今天；今天没听则从昨天往前算）。含其他设备的时长。 */
    fun streakDays(): Int {
        val d = _state.value.mergedDaily()
        var cursor = LocalDate.now()
        if ((d[cursor.toString()] ?: 0L) <= 0L) cursor = cursor.minusDays(1)
        var n = 0
        while ((d[cursor.toString()] ?: 0L) > 0L) {
            n++
            cursor = cursor.minusDays(1)
        }
        return n
    }

    /** 过去 [weeks] 周 × 7 天，按周一开头排列，供「我的」贡献格使用。含其他设备。 */
    fun contributionGrid(weeks: Int = 12): List<Pair<LocalDate, Long>> {
        val today = LocalDate.now()
        val end = today.plusDays((7 - today.dayOfWeek.value).toLong())
        val start = end.minusDays((weeks * 7 - 1).toLong())
        val d = _state.value.mergedDaily()
        return (0 until weeks * 7).map { i ->
            val date = start.plusDays(i.toLong())
            date to (d[date.toString()] ?: 0L)
        }
    }
}
