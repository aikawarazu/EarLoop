package com.lingua.app.data.store

import org.json.JSONArray
import org.json.JSONObject

/**
 * 单元 id 改名迁移：服务端发布 release 时把旧单元 id 的进度写到新 id 下
 * （unitAliases: oldId -> newId）。网页与 Hub 已经按别名迁移；App 端本地状态
 * 与进度同步文档也必须跟着改名，否则升级到新 release 后旧进度会「消失」。
 *
 * 规则与服务端 backend/hub/progress.py 保持一致：
 * - 链式改名 old -> mid -> new 最终落到最后一个，并防环；
 * - 合并到同一个新 id 时：完成时间取更早的有效值、播放位置取 posAt 最新、
 *   收藏 / 播单条目取操作时间最新、播单句级进度取更靠后的值。
 */
object UnitAliases {

    /** 规整别名表：链式改名落到最终 id，去掉自映射与空值。 */
    fun normalize(raw: Map<String, String>): Map<String, String> {
        val clean = LinkedHashMap<String, String>()
        raw.forEach { (old, new) ->
            val from = old.trim()
            val to = new.trim()
            if (from.isNotEmpty() && to.isNotEmpty() && from != to) clean[from] = to
        }
        val out = LinkedHashMap<String, String>()
        clean.forEach { (old, new) ->
            var cur = new
            val seen = HashSet<String>()
            seen += old
            while (true) {
                val next = clean[cur] ?: break
                if (next == cur || next in seen) break
                seen += cur
                cur = next
            }
            if (cur != old) out[old] = cur
        }
        return out
    }

    fun fromJson(o: JSONObject?): Map<String, String> {
        if (o == null) return emptyMap()
        val raw = LinkedHashMap<String, String>()
        o.keys().forEach { key ->
            val value = o.optString(key, "")
            if (value.isNotBlank()) raw[key] = value
        }
        return normalize(raw)
    }

    fun toJson(m: Map<String, String>): JSONObject {
        val o = JSONObject()
        m.forEach { (k, v) -> o.put(k, v) }
        return o
    }

    fun resolveAliases(raw: Map<String, Map<String, String>>): Map<String, Map<String, String>> {
        if (raw.isEmpty()) return emptyMap()
        return raw.mapValues { normalize(it.value) }.filterValues { it.isNotEmpty() }
    }

    fun resolveUnit(
        aliases: Map<String, Map<String, String>>,
        courseId: String,
        unitId: String
    ): String = aliases[courseId]?.get(unitId)?.takeIf { it.isNotBlank() } ?: unitId

    /** 形如 "课程id|单元id" 或 "课程id|单元id|附加段" 的 key（含收藏 / 播单条目）。 */
    fun renamePairKey(key: String, aliases: Map<String, Map<String, String>>): String {
        val parts = key.split('|')
        if (parts.size < 2) return key
        val newUid = aliases[parts[0]]?.get(parts[1]) ?: return key
        if (newUid.isBlank() || newUid == parts[1]) return key
        return (listOf(parts[0], newUid) + parts.drop(2)).joinToString("|")
    }

    /** marks 表 key：fav|课程|单元|句、plref|播单|课程|单元|句，其余（pl|、goal、plan）不动。 */
    fun renameMarkKey(key: String, aliases: Map<String, Map<String, String>>): String {
        return when {
            key.startsWith("fav|") -> "fav|" + renamePairKey(key.removePrefix("fav|"), aliases)
            key.startsWith("plref|") -> {
                val rest = key.removePrefix("plref|")
                val parts = rest.split('|').toMutableList()
                if (parts.size < 4) {
                    key
                } else {
                    val newUid = aliases[parts[1]]?.get(parts[2])
                    if (newUid.isNullOrBlank() || newUid == parts[2]) {
                        key
                    } else {
                        parts[2] = newUid
                        "plref|" + parts.joinToString("|")
                    }
                }
            }
            else -> key
        }
    }

    private fun renameRef(r: Ref, aliases: Map<String, Map<String, String>>): Ref {
        if (r.courseId.isBlank()) return r
        val uid = resolveUnit(aliases, r.courseId, r.unitId)
        return if (uid == r.unitId) r else r.copy(unitId = uid)
    }

    private fun mergePlanDone(
        entries: List<Pair<String, Long>>
    ): Map<String, Long> {
        val out = LinkedHashMap<String, Long>()
        entries.forEach { (key, value) ->
            val prev = out[key]
            out[key] = when {
                prev == null -> value
                prev <= 0L -> value
                value <= 0L -> prev
                else -> minOf(prev, value)
            }
        }
        return out
    }

    private fun mergePlanSkipped(
        entries: List<Pair<String, Skipped>>
    ): Map<String, Skipped> {
        val out = LinkedHashMap<String, Skipped>()
        entries.forEach { (key, value) ->
            val prev = out[key]
            out[key] = if (prev == null || value.at >= prev.at) value else prev
        }
        return out
    }

    /** 本地 StoreState 全量 key 迁移（幂等；没有别名或没有变化时返回原对象）。 */
    fun applyToState(
        st: StoreState,
        rawAliases: Map<String, Map<String, String>>
    ): StoreState {
        val aliases = resolveAliases(rawAliases)
        if (aliases.isEmpty()) return st

        val completed = LinkedHashSet<String>()
        st.completed.forEach { completed += renamePairKey(it, aliases) }

        val completedAt = LinkedHashMap<String, Long>()
        st.completedAt.forEach { (key, value) ->
            val nk = renamePairKey(key, aliases)
            val prev = completedAt[nk]
            completedAt[nk] = when {
                prev == null -> value
                prev <= 0L -> value
                value <= 0L -> prev
                else -> minOf(prev, value)
            }
        }

        val lastUnit = st.lastUnitId?.let { uid ->
            val cid = st.lastCourseId.orEmpty()
            if (cid.isBlank()) uid else resolveUnit(aliases, cid, uid)
        }

        val favorites = st.favorites.map { renameRef(it, aliases) }.distinct()
        val playlists = st.playlists.map { p ->
            p.copy(refs = p.refs.map { renameRef(it, aliases) }.distinct())
        }

        val marks = LinkedHashMap<String, Long>()
        st.marks.forEach { (key, value) ->
            val nk = renameMarkKey(key, aliases)
            val prev = marks[nk]
            marks[nk] = if (prev == null) value else maxOf(prev, value)
        }

        val playlistProgress = st.playlistProgress.mapValues { (_, inner) ->
            val out = LinkedHashMap<String, Int>()
            inner.forEach { (key, seg) ->
                val nk = renamePairKey(key, aliases)
                val prev = out[nk]
                out[nk] = if (prev == null) seg else maxOf(prev, seg)
            }
            out
        }

        val playlistLastRef = st.playlistLastRef.mapValues { (_, value) ->
            renamePairKey(value, aliases)
        }

        val historyByKey = LinkedHashMap<Pair<String, String>, HistoryEntry>()
        st.history.forEach { h ->
            val nh = HistoryEntry(
                h.courseId,
                resolveUnit(aliases, h.courseId, h.unitId),
                h.at
            )
            val key = nh.courseId to nh.unitId
            val old = historyByKey[key]
            if (old == null || nh.at > old.at) historyByKey[key] = nh
        }
        val history = historyByKey.values.sortedByDescending { it.at }.take(200)

        val recentHidden = st.recentHidden.map { renamePairKey(it, aliases) }.toSet()
        val queueRefs = st.queueRefs.map { renameRef(it, aliases) }.distinct()

        val plan = st.plan?.let { p ->
            val unitKeys = p.units.map { renamePairKey(it, aliases) }.distinct()
            val removed = p.removed.map { renamePairKey(it, aliases) }.toSet()
            val done = mergePlanDone(p.done.map { (k, v) -> renamePairKey(k, aliases) to v })
            val skipped = mergePlanSkipped(
                p.skipped.map { (k, v) -> renamePairKey(k, aliases) to v }
            )
            val todayKeys = p.todayTaskKeys.map { renamePairKey(it, aliases) }.distinct()
            p.copy(
                units = unitKeys,
                removed = removed,
                done = done,
                skipped = skipped,
                todayTaskKeys = todayKeys
            )
        }

        return st.copy(
            completed = completed,
            completedAt = completedAt,
            lastUnitId = lastUnit,
            favorites = favorites,
            playlists = playlists,
            marks = marks,
            playlistProgress = playlistProgress,
            playlistLastRef = playlistLastRef,
            history = history,
            recentHidden = recentHidden,
            queueRefs = queueRefs,
            plan = plan
        )
    }

    /**
     * 进度同步文档（服务端 / 上传载荷）按别名改名并合并。
     * 字段形状与 backend/hub/progress.py 的进度文档一致。
     */
    fun applyToDoc(
        doc: JSONObject,
        rawAliases: Map<String, Map<String, String>>
    ): JSONObject {
        val aliases = resolveAliases(rawAliases)
        if (aliases.isEmpty()) return doc
        val out = JSONObject(doc.toString())

        out.optJSONObject("units")?.let { units ->
            val renamed = JSONObject()
            val keys = units.keys()
            while (keys.hasNext()) {
                val key = keys.next()
                val value = units.optJSONObject(key) ?: continue
                val nk = renamePairKey(key, aliases)
                val prev = renamed.optJSONObject(nk)
                renamed.put(nk, if (prev == null) JSONObject(value.toString()) else mergeDocUnit(prev, value))
            }
            out.put("units", renamed)
        }

        out.optJSONObject("last")?.let { last ->
            val cid = last.optString("courseId", "")
            if (cid.isNotBlank()) {
                val uid = last.optString("unitId", "")
                val nk = resolveUnit(aliases, cid, uid)
                if (nk != uid) last.put("unitId", nk)
            }
        }

        renameRefMap(out.optJSONObject("favorites"), aliases)?.let { out.put("favorites", it) }

        out.optJSONObject("playlists")?.let { playlists ->
            val pKeys = playlists.keys()
            while (pKeys.hasNext()) {
                val pid = pKeys.next()
                val pl = playlists.optJSONObject(pid) ?: continue
                renameRefMap(pl.optJSONObject("refs"), aliases)?.let { pl.put("refs", it) }
            }
        }

        out.optJSONObject("plan")?.let { plan ->
            if (plan.has("units")) plan.put("units", renameKeyArray(plan.optJSONArray("units"), aliases))
            if (plan.has("removed")) plan.put("removed", renameKeyArray(plan.optJSONArray("removed"), aliases))
            renamePlanDone(plan.optJSONObject("done"), aliases)?.let { plan.put("done", it) }
            renamePlanSkipped(plan.optJSONObject("skipped"), aliases)?.let { plan.put("skipped", it) }
        }
        return out
    }

    private fun mergeDocUnit(cur: JSONObject, inc: JSONObject): JSONObject {
        val out = JSONObject(cur.toString())
        val curPosAt = cur.optLong("posAt", 0L)
        val incPosAt = inc.optLong("posAt", 0L)
        if (incPosAt > 0L && incPosAt >= curPosAt) {
            out.put("seg", inc.optInt("seg", out.optInt("seg", 0)))
            out.put("posAt", incPosAt)
            if (inc.has("posMs")) {
                out.put("posMs", inc.optLong("posMs", 0L))
            }
        }
        if (inc.optBoolean("done", false) || inc.optLong("doneAt", 0L) > 0L) {
            out.put("done", true)
        }
        val incDoneAt = inc.optLong("doneAt", 0L)
        if (incDoneAt > 0L) {
            val prevDoneAt = out.optLong("doneAt", 0L)
            out.put("doneAt", if (prevDoneAt <= 0L) incDoneAt else minOf(prevDoneAt, incDoneAt))
        }
        inc.optJSONObject("seconds")?.let { seconds ->
            val merged = out.optJSONObject("seconds")?.let { JSONObject(it.toString()) } ?: JSONObject()
            val keys = seconds.keys()
            while (keys.hasNext()) {
                val did = keys.next()
                val sec = seconds.optLong(did, 0L)
                val old = merged.optLong(did, 0L)
                if (sec > old) merged.put(did, sec)
            }
            out.put("seconds", merged)
        }
        return out
    }

    private fun renameRefMap(
        map: JSONObject?,
        aliases: Map<String, Map<String, String>>
    ): JSONObject? {
        if (map == null) return null
        val renamed = JSONObject()
        val keys = map.keys()
        while (keys.hasNext()) {
            val key = keys.next()
            val nk = renamePairKey(key, aliases)
            val value = map.opt(key)
            val prev = renamed.opt(nk)
            if (prev is JSONObject && value is JSONObject) {
                if (value.optLong("at", 0L) >= prev.optLong("at", 0L)) {
                    renamed.put(nk, JSONObject(value.toString()))
                }
            } else {
                renamed.put(nk, value)
            }
        }
        return renamed
    }

    private fun renameKeyArray(
        arr: JSONArray?,
        aliases: Map<String, Map<String, String>>
    ): JSONArray {
        val out = JSONArray()
        val seen = HashSet<String>()
        if (arr != null) {
            for (i in 0 until arr.length()) {
                val raw = arr.optString(i, "")
                if (raw.isBlank()) continue
                val nk = renamePairKey(raw, aliases)
                if (nk.isNotBlank() && seen.add(nk)) out.put(nk)
            }
        }
        return out
    }

    private fun renamePlanDone(
        map: JSONObject?,
        aliases: Map<String, Map<String, String>>
    ): JSONObject? {
        if (map == null) return null
        val renamed = JSONObject()
        val keys = map.keys()
        while (keys.hasNext()) {
            val key = keys.next()
            val nk = renamePairKey(key, aliases)
            val value = map.optLong(key, 0L)
            val prev = if (renamed.has(nk)) renamed.optLong(nk, 0L) else null
            val merged = when {
                prev == null -> value
                prev <= 0L -> value
                value <= 0L -> prev
                else -> minOf(prev, value)
            }
            renamed.put(nk, merged)
        }
        return renamed
    }

    private fun renamePlanSkipped(
        map: JSONObject?,
        aliases: Map<String, Map<String, String>>
    ): JSONObject? {
        if (map == null) return null
        val renamed = JSONObject()
        val keys = map.keys()
        while (keys.hasNext()) {
            val key = keys.next()
            val value = map.optJSONObject(key) ?: continue
            val nk = renamePairKey(key, aliases)
            val prev = renamed.optJSONObject(nk)
            if (prev == null || value.optLong("at", 0L) >= prev.optLong("at", 0L)) {
                renamed.put(nk, JSONObject(value.toString()))
            }
        }
        return renamed
    }
}
