package com.lingua.app.data.net

import android.content.Context
import android.os.Build
import com.lingua.app.data.store.AppGraph
import com.lingua.app.data.store.MarkKey
import com.lingua.app.data.store.Plan
import com.lingua.app.data.store.Playlist
import com.lingua.app.data.store.Ref
import com.lingua.app.data.store.Skipped
import com.lingua.app.data.store.StoreState
import com.lingua.app.data.store.UnitAliases
import java.net.HttpURLConnection
import java.net.URL
import java.util.UUID
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.withContext
import org.json.JSONArray
import org.json.JSONObject

/**
 * 学习进度同步：手机 ↔ 局域网资源站（单用户，无需账号）。
 *
 * 服务端 `backend/hub/progress.py` 负责合并，客户端只做两件事：
 * 1. 把本地状态翻成中立文档上传（每日时长按设备分片、完成记录带 done 标记）；
 * 2. 把服务端合并结果写回本地（本机时长保留在 daily，其他设备放进 remoteDaily）。
 *
 * 关键取舍：上传只传「本机贡献」。如果把跨设备汇总写回 daily，下一次上传会把它
 * 当成手机自己的时长，服务端再取最大值就会翻倍。
 */
object ProgressSync {

    data class Status(
        val running: Boolean = false,
        val lastAt: Long = 0L,
        val message: String? = null,
        val error: String? = null
    )

    private val _status = MutableStateFlow(Status())
    val status: StateFlow<Status> = _status

    private const val SP = "lingua-progress-sync"
    private const val K_DEVICE = "deviceId"
    private const val K_LAST_AT = "lastSyncAt"

    /** 自动同步的最小间隔，避免每次回到前台都打一次请求。 */
    private const val MIN_INTERVAL_MS = 60_000L

    fun deviceId(ctx: Context): String {
        val sp = ctx.applicationContext.getSharedPreferences(SP, Context.MODE_PRIVATE)
        val saved = sp.getString(K_DEVICE, "") ?: ""
        if (saved.isNotBlank()) return saved
        val id = "android-" + UUID.randomUUID().toString().replace("-", "").take(10)
        sp.edit().putString(K_DEVICE, id).apply()
        return id
    }

    fun lastSyncAt(ctx: Context): Long =
        ctx.applicationContext.getSharedPreferences(SP, Context.MODE_PRIVATE)
            .getLong(K_LAST_AT, 0L)

    /** 刷新状态条上的时间（进程重启后从磁盘恢复）。 */
    fun refreshStatus(ctx: Context) {
        val at = lastSyncAt(ctx)
        if (_status.value.lastAt != at) _status.value = _status.value.copy(lastAt = at)
    }

    private fun deviceName(): String =
        "${Build.MANUFACTURER} ${Build.MODEL}".trim().ifBlank { "Android" }

    // ---------------------------------------------------------------- 上传

    fun buildDoc(ctx: Context, st: StoreState): JSONObject = buildDoc(st, deviceId(ctx))

    /**
     * 纯函数版本（不做 IO），单测直接调用。
     *
     * 位置协议：单元与 last 都带 `posMs` + `posAt`。`posMs < 0` 表示本机不知道
     * 毫秒位置（旧版状态文件升级上来），这时**不写**这个字段 —— 服务端把「缺字段」
     * 与「位置为 0」分开处理，缺字段不会把另一端记下的秒级位置抹掉。
     */
    internal fun buildDoc(st: StoreState, did: String): JSONObject {
        val o = JSONObject()

        // 每日时长：只写本机这一片
        val days = JSONObject()
        st.daily.forEach { (date, sec) ->
            if (sec > 0) days.put(date, JSONObject().put(did, sec))
        }
        o.put("days", days)

        // 单元：完成记录 + 当前播放位置
        val units = JSONObject()
        st.completed.forEach { key ->
            units.put(
                key,
                JSONObject()
                    .put("done", true)
                    .put("doneAt", st.completedAt[key] ?: 0L)
            )
        }
        val lastCourse = st.lastCourseId.orEmpty()
        val lastUnit = st.lastUnitId.orEmpty()
        if (lastUnit.isNotBlank()) {
            val key = "$lastCourse|$lastUnit"
            val u = units.optJSONObject(key) ?: JSONObject()
            u.put("seg", st.lastSeg)
            u.put("posAt", st.lastAt)
            if (st.lastPosMs >= 0L) u.put("posMs", st.lastPosMs)
            units.put(key, u)
        }
        o.put("units", units)

        if (lastUnit.isNotBlank()) {
            val last = JSONObject()
                .put("courseId", lastCourse)
                .put("unitId", lastUnit)
                .put("seg", st.lastSeg)
                .put("at", st.lastAt)
            if (st.lastPosMs >= 0L) last.put("posMs", st.lastPosMs)
            o.put("last", last)
        }

        o.put("favorites", favoritesJson(st))
        o.put("playlists", playlistsJson(st))
        planJson(st)?.let { o.put("plan", it) }

        val goalAt = st.marks["goal"] ?: 0L
        if (goalAt > 0L) {
            o.put(
                "settings",
                JSONObject()
                    .put("goalMinutes", st.settings.goalMinutes)
                    .put("at", goalAt)
            )
        }
        return o
    }

    /** 收藏：现有条目 at = 最后增删时间；marks 里有、列表里没有的就是墓碑。 */
    private fun favoritesJson(st: StoreState): JSONObject {
        val out = JSONObject()
        st.favorites.forEach { r ->
            out.put(
                MarkKey.ref(r),
                JSONObject()
                    .put("cid", r.courseId)
                    .put("uid", r.unitId)
                    .put("seg", r.seg)
                    .put("at", st.marks[MarkKey.fav(r)] ?: 1L)
                    .put("deletedAt", 0L)
            )
        }
        st.marks.forEach { (key, at) ->
            if (!key.startsWith("fav|")) return@forEach
            val refKey = key.removePrefix("fav|")
            if (out.has(refKey)) return@forEach
            val parts = refKey.split('|')
            if (parts.size < 3) return@forEach
            out.put(
                refKey,
                JSONObject()
                    .put("cid", parts[0])
                    .put("uid", parts[1])
                    .put("seg", parts[2].toIntOrNull() ?: -1)
                    .put("at", at)
                    .put("deletedAt", at)
            )
        }
        return out
    }

    /** 播单：列表与条目都带 at；删除的播单 / 条目写成墓碑。 */
    private fun playlistsJson(st: StoreState): JSONObject {
        val out = JSONObject()
        st.playlists.forEach { p ->
            val refs = JSONObject()
            p.refs.forEach { r ->
                refs.put(
                    MarkKey.ref(r),
                    JSONObject()
                        .put("cid", r.courseId)
                        .put("uid", r.unitId)
                        .put("seg", r.seg)
                        .put("at", st.marks[MarkKey.playlistRef(p.id, r)] ?: 1L)
                        .put("deletedAt", 0L)
                )
            }
            out.put(
                p.id,
                JSONObject()
                    .put("name", p.name)
                    .put("at", st.marks[MarkKey.playlist(p.id)] ?: 1L)
                    .put("deletedAt", 0L)
                    .put("refs", refs)
            )
        }
        st.marks.forEach { (key, at) ->
            when {
                key.startsWith("pl|") -> {
                    val id = key.removePrefix("pl|")
                    if (!out.has(id)) {
                        out.put(
                            id,
                            JSONObject()
                                .put("name", "")
                                .put("at", at)
                                .put("deletedAt", at)
                                .put("refs", JSONObject())
                        )
                    }
                }
                key.startsWith("plref|") -> {
                    val rest = key.removePrefix("plref|")
                    val parts = rest.split('|')
                    if (parts.size < 4) return@forEach
                    val pid = parts[0]
                    val target = out.optJSONObject(pid) ?: return@forEach
                    val refs = target.optJSONObject("refs") ?: JSONObject()
                    val refKey = parts.drop(1).joinToString("|")
                    if (!refs.has(refKey)) {
                        refs.put(
                            refKey,
                            JSONObject()
                                .put("cid", parts[1])
                                .put("uid", parts[2])
                                .put("seg", parts[3].toIntOrNull() ?: -1)
                                .put("at", at)
                                .put("deletedAt", at)
                        )
                        target.put("refs", refs)
                    }
                }
            }
        }
        return out
    }

    private fun planJson(st: StoreState): JSONObject? {
        val p = st.plan
        if (p == null) {
            val at = st.marks["plan"] ?: return null
            return JSONObject().put("cleared", true).put("at", at)
        }
        return JSONObject()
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
            .put("at", p.updatedAt)
    }

    // ---------------------------------------------------------------- 下载合并

    fun applyDoc(ctx: Context, doc: JSONObject) {
        val did = deviceId(ctx)
        val aliases = localAliases()
        val renamed = UnitAliases.applyToDoc(doc, aliases)
        if (aliases.isNotEmpty()) {
            runCatching { AppGraph.store.applyUnitAliases(aliases) }
        }
        AppGraph.store.mutate { st -> merge(st, renamed, did) }
    }

    /** 已安装课程随身携带的 unitAliases；读取失败不影响进度同步。 */
    private fun localAliases(): Map<String, Map<String, String>> =
        runCatching { AppGraph.registry.allUnitAliases() }.getOrElse { emptyMap() }

    private fun merge(st: StoreState, doc: JSONObject, did: String): StoreState {
        // 其他设备的每日时长：服务端文档里按设备分片，本机那片不重复计入
        val remote = mutableMapOf<String, Long>()
        doc.optJSONObject("days")?.let { days ->
            days.keys().forEach { date ->
                val per = days.optJSONObject(date) ?: return@forEach
                var others = 0L
                per.keys().forEach { d ->
                    if (d != did) others += per.optLong(d, 0L)
                }
                if (others > 0L) remote[date] = others
            }
        }

        val completed = st.completed.toMutableSet()
        val completedAt = st.completedAt.toMutableMap()
        doc.optJSONObject("units")?.let { units ->
            units.keys().forEach { key ->
                val u = units.optJSONObject(key) ?: return@forEach
                val doneAt = u.optLong("doneAt", 0L)
                if (!u.optBoolean("done") && doneAt <= 0L) return@forEach
                completed += key
                if (doneAt > 0L) {
                    val prev = completedAt[key] ?: 0L
                    completedAt[key] = if (prev <= 0L) doneAt else minOf(prev, doneAt)
                }
            }
        }

        var lastCourse = st.lastCourseId
        var lastUnit = st.lastUnitId
        var lastSeg = st.lastSeg
        var lastAt = st.lastAt
        var lastPosMs = st.lastPosMs
        // 续播锚点取「units 与 last 中 posAt 最新的一条」：网页只把位置写在 units 里，
        // 旧版本这里只看 last，导致网页听完的课在手机上仍从旧位置开始。
        val remotePos = newestPosition(doc)
        if (remotePos != null && remotePos.at > lastAt && remotePos.unitId.isNotBlank()) {
            lastCourse = remotePos.courseId.ifBlank { lastCourse.orEmpty() }
            lastUnit = remotePos.unitId
            lastSeg = remotePos.seg
            lastAt = remotePos.at
            // 远端没带 posMs 时记为未知，别拿 0 去覆盖服务端已有位置
            lastPosMs = remotePos.posMs ?: -1L
        }

        // 服务端墓碑 key → 删除时间。墓碑项本身跳过，但本地可能还留着删除前的旧副本；
        // 并回本地项时必须按「最后操作时间」做 LWW，否则删除永远传播不到这台设备。
        val favTombstones = mutableMapOf<String, Long>()
        val playlistTombstones = mutableMapOf<String, Long>()

        val favorites = mutableListOf<Ref>()
        doc.optJSONObject("favorites")?.let { f ->
            f.keys().forEach { key ->
                val o = f.optJSONObject(key) ?: return@forEach
                val deletedAt = o.optLong("deletedAt", 0L)
                if (deletedAt > 0L) {
                    favTombstones[key] = deletedAt
                    return@forEach
                }
                val cid = o.optString("cid")
                val uid = o.optString("uid")
                if (cid.isBlank() || uid.isBlank()) return@forEach
                val r = Ref(uid, o.optInt("seg", -1), cid)
                if (!favorites.contains(r)) favorites += r
            }
        }

        val lists = mutableListOf<Playlist>()
        doc.optJSONObject("playlists")?.let { ps ->
            ps.keys().forEach { pid ->
                val p = ps.optJSONObject(pid) ?: return@forEach
                val deletedAt = p.optLong("deletedAt", 0L)
                if (deletedAt > 0L) {
                    playlistTombstones[pid] = deletedAt
                    return@forEach
                }
                val refs = mutableListOf<Ref>()
                p.optJSONObject("refs")?.let { rs ->
                    rs.keys().forEach { k ->
                        val o = rs.optJSONObject(k) ?: return@forEach
                        if (o.optLong("deletedAt", 0L) > 0L) return@forEach
                        val cid = o.optString("cid")
                        val uid = o.optString("uid")
                        if (cid.isBlank() || uid.isBlank()) return@forEach
                        val r = Ref(uid, o.optInt("seg", -1), cid)
                        if (!refs.contains(r)) refs += r
                    }
                }
                lists += Playlist(pid, p.optString("name"), refs)
            }
        }
        // 同步窗口内刚建的播单别被覆盖掉；本地新增收藏也不能被服务端清单抹掉。
        // 但服务端墓碑优先：只有本地在删除之后又重新操作过，才算「删后重新加回」，允许并回。
        st.playlists.forEach { local ->
            if (lists.none { it.id == local.id }) {
                val tombAt = playlistTombstones[local.id] ?: 0L
                val localAt = st.marks[MarkKey.playlist(local.id)] ?: 0L
                if (keptAfterTombstone(tombAt, localAt)) lists += local
            }
        }
        st.favorites.forEach { local ->
            if (!favorites.contains(local)) {
                val key = MarkKey.ref(local)
                val tombAt = favTombstones[key] ?: 0L
                val localAt = st.marks[MarkKey.fav(local)] ?: 0L
                if (keptAfterTombstone(tombAt, localAt)) favorites += local
            }
        }

        val plan = mergePlan(st.plan, doc.optJSONObject("plan"))
        val remoteSettings = doc.optJSONObject("settings")
        val goal = remoteSettings?.optInt("goalMinutes", 0) ?: 0
        val goalAt = remoteSettings?.optLong("at", 0L) ?: 0L
        val localGoalAt = st.marks["goal"] ?: 0L

        return st.copy(
            favorites = if (doc.has("favorites")) favorites else st.favorites,
            playlists = if (doc.has("playlists")) lists else st.playlists,
            daily = st.daily,
            remoteDaily = remote,
            lastCourseId = lastCourse,
            lastUnitId = lastUnit,
            lastSeg = lastSeg,
            lastAt = lastAt,
            lastPosMs = lastPosMs,
            completed = completed,
            completedAt = completedAt,
            plan = plan,
            settings = if (goal > 0 && goalAt >= localGoalAt) {
                st.settings.copy(goalMinutes = goal)
            } else {
                st.settings
            }
        )
    }

    /** 计划参数取 updatedAt 更新的一份；done 永远并集，统计不因删除课程而丢。 */
    private fun mergePlan(local: Plan?, remote: JSONObject?): Plan? {
        if (remote == null) return local
        val at = remote.optLong("at", 0L)
        if (remote.optBoolean("cleared")) {
            return if (local == null || at >= local.updatedAt) null else local
        }
        if (remote.length() == 0) return local

        val useRemote = local == null || at >= local.updatedAt
        val paramsChanged = useRemote && local != null && at != local.updatedAt
        val done = mutableMapOf<String, Long>()
        local?.done?.let { done.putAll(it) }
        remote.optJSONObject("done")?.let { d ->
            d.keys().forEach { key ->
                val ts = d.optLong(key, 0L)
                val old = done[key] ?: 0L
                done[key] = when {
                    old <= 0L -> ts
                    ts > 0L -> minOf(old, ts)
                    else -> old
                }
            }
        }

        val units = if (useRemote) {
            val arr = remote.optJSONArray("units") ?: JSONArray()
            (0 until arr.length()).map { arr.optString(it) }.filter { it.isNotBlank() }
        } else {
            local?.units.orEmpty()
        }
        val intervals = if (useRemote) {
            val arr = remote.optJSONArray("intervals") ?: JSONArray()
            (0 until arr.length()).map { arr.optInt(it) }.filter { it > 0 }
        } else {
            local?.intervals.orEmpty()
        }
        // removed 属于「课程清单」这一组参数，跟着 params 整体 LWW，不单独合并。
        // 远端没带这个字段（旧版 Hub）时保留本地值，别把本机移出的课程抹掉。
        val removed = if (useRemote && remote.has("removed")) {
            val arr = remote.optJSONArray("removed") ?: JSONArray()
            (0 until arr.length()).map { arr.optString(it) }.filter { it.isNotBlank() }.toSet()
        } else {
            local?.removed.orEmpty()
        }
        // 跳过记录逐条 LWW：跳过和撤销都要能传播，所以比的是操作时间而不是 on。
        val skipped = mutableMapOf<String, Skipped>()
        local?.skipped?.let { skipped.putAll(it) }
        remote.optJSONObject("skipped")?.let { d ->
            d.keys().forEach { key ->
                val v = d.optJSONObject(key) ?: return@forEach
                val incoming = Skipped(v.optLong("at", 0L), v.optBoolean("on", true))
                val cur = skipped[key]
                if (cur == null || incoming.at >= cur.at) skipped[key] = incoming
            }
        }

        return Plan(
            startDate = if (useRemote) remote.optString("startDate") else local?.startDate.orEmpty(),
            dailyNew = if (useRemote) remote.optInt("dailyNew", 3) else local?.dailyNew ?: 3,
            intervals = intervals.ifEmpty { listOf(1, 2, 4, 7, 15) },
            maxDaily = if (useRemote) remote.optInt("maxDaily", 12) else local?.maxDaily ?: 12,
            units = units,
            done = done,
            removed = removed,
            skipped = skipped,
            createdAt = if (useRemote) remote.optLong("createdAt") else local?.createdAt ?: 0L,
            updatedAt = if (useRemote) at else local?.updatedAt ?: 0L,
            // 当天清单是本机快照，不从服务端同步；参数被远端改写时作废，下次进入重新生成。
            todayDate = if (paramsChanged) "" else local?.todayDate.orEmpty(),
            todayTaskKeys = if (paramsChanged) emptyList() else local?.todayTaskKeys.orEmpty()
        )
    }

    // ---------------------------------------------------------------- 网络

    suspend fun sync(ctx: Context, force: Boolean = false): Result<String> =
        withContext(Dispatchers.IO) {
            val st = AppGraph.store.state.value
            val host = st.settings.lanHost
            val port = st.settings.lanPort
            if (host.isBlank()) {
                return@withContext Result.failure(IllegalStateException("还没有连接资源站"))
            }
            LanNet.blockReason(ctx)?.let {
                return@withContext Result.failure(IllegalStateException(it))
            }

            val now = System.currentTimeMillis()
            val last = lastSyncAt(ctx)
            if (!force && now - last < MIN_INTERVAL_MS) {
                return@withContext Result.success("刚刚同步过")
            }

            _status.value = _status.value.copy(running = true, error = null, message = null)
            try {
                val aliases = localAliases()
                val uploadDoc = UnitAliases.applyToDoc(buildDoc(ctx, st), aliases)
                val payload = JSONObject()
                    .put("device", JSONObject().put("id", deviceId(ctx)).put("name", deviceName()))
                    .put("doc", uploadDoc)
                val text = post(host, port, payload.toString())
                val resp = JSONObject(text)
                val doc = resp.optJSONObject("doc")
                    ?: throw IllegalStateException("服务端没有返回进度")
                applyDoc(ctx, doc)

                val at = System.currentTimeMillis()
                ctx.applicationContext.getSharedPreferences(SP, Context.MODE_PRIVATE)
                    .edit().putLong(K_LAST_AT, at).apply()
                _status.value = Status(lastAt = at, message = "已同步")
                Result.success("已同步")
            } catch (e: Exception) {
                val msg = e.message ?: "同步失败"
                _status.value = _status.value.copy(running = false, error = msg)
                RemoteLog.log("ProgressSync", "sync failed: $msg")
                Result.failure(e)
            }
        }

    /** 启动 / 回到前台时调用；失败静默，只在状态条里留一行。 */
    suspend fun autoSync(ctx: Context) {
        val st = AppGraph.store.state.value
        if (st.settings.lanHost.isBlank()) return
        sync(ctx, force = false)
    }

    private fun post(host: String, port: Int, body: String): String {
        val base = AppGraph.lan.baseUrl(host, port)
        val conn = (URL("$base/api/v1/progress").openConnection() as HttpURLConnection).apply {
            requestMethod = "POST"
            connectTimeout = 6_000
            readTimeout = 20_000
            doOutput = true
            setRequestProperty("Content-Type", "application/json; charset=utf-8")
            setRequestProperty("User-Agent", "Lingua/1.0 (progress sync)")
        }
        return try {
            conn.outputStream.use { it.write(body.toByteArray(Charsets.UTF_8)) }
            val code = conn.responseCode
            if (code !in 200..299) {
                val err = conn.errorStream?.bufferedReader(Charsets.UTF_8)
                    ?.use { it.readText() }?.take(160)
                throw IllegalStateException("HTTP $code ${err.orEmpty()}".trim())
            }
            conn.inputStream.bufferedReader(Charsets.UTF_8).use { it.readText() }
        } finally {
            conn.disconnect()
        }
    }
}

/**
 * 服务端墓碑与本地旧项的 LWW 判定：是否允许把本地项并回。
 *
 * tombAt <= 0 表示服务端没有墓碑（本地新增或服务端本就没有记录），应并回；
 * 有墓碑时，只有本地最后操作时间严格晚于删除时间（删后又重新加回）才并回，
 * 否则本地只是删除前的旧副本，必须让服务端的删除生效。
 */
internal fun keptAfterTombstone(tombAt: Long, localAt: Long): Boolean =
    tombAt <= 0L || localAt > tombAt

/** 服务端文档里的一条续播位置。posMs 为 null = 载荷没带毫秒位置（旧客户端）。 */
internal data class DocPosition(
    val courseId: String,
    val unitId: String,
    val seg: Int,
    val posMs: Long?,
    val at: Long
)

/**
 * 取服务端文档里 posAt 最新的一条位置（units 与 last 一起比）。
 *
 * 为什么不能只看 last：网页端的位置主要写在 units 里，last 只是「最近一条」的副本；
 * 只看 last 会让「网页听到第 6 秒」在手机上永远读不到。posAt <= 0 的条目是
 * 「只有完成记录、没有位置」的占位，不参与比较，否则会把本机锚点拉回第 0 句。
 */
internal fun newestPosition(doc: JSONObject): DocPosition? {
    var best: DocPosition? = null
    doc.optJSONObject("units")?.let { units ->
        units.keys().forEach { key ->
            val u = units.optJSONObject(key) ?: return@forEach
            val at = u.optLong("posAt", 0L)
            if (at <= 0L) return@forEach
            val parts = key.split('|')
            if (parts.size < 2 || parts[1].isBlank()) return@forEach
            if (best == null || at > best!!.at) {
                best = DocPosition(
                    courseId = parts[0],
                    unitId = parts[1],
                    seg = u.optInt("seg", 0),
                    posMs = if (u.has("posMs")) u.optLong("posMs", 0L) else null,
                    at = at
                )
            }
        }
    }
    doc.optJSONObject("last")?.let { l ->
        val at = l.optLong("at", 0L)
        val unit = l.optString("unitId", "")
        if (at > 0L && unit.isNotBlank() && (best == null || at > best!!.at)) {
            best = DocPosition(
                courseId = l.optString("courseId", ""),
                unitId = unit,
                seg = l.optInt("seg", 0),
                posMs = if (l.has("posMs")) l.optLong("posMs", 0L) else null,
                at = at
            )
        }
    }
    return best
}
