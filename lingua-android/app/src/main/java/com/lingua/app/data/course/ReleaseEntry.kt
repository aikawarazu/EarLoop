package com.lingua.app.data.course

import org.json.JSONArray
import org.json.JSONObject

/**
 * 服务端 release 的 entry.json 只放课程元信息与「每期的单元入口指针」，
 * 单元 JSON（含音频 / 字幕 / 原文地址）要按 units[].entry 再取一次。
 * 这里负责识别并补全成 App 现有的完整课程包 JSON，导入 / 更新路径都走它。
 */
object ReleaseEntry {

    /** 判断是否是需要补全的 release entry（单元只有入口指针，没有可直接播放的轨道）。 */
    fun isLazyEntry(o: JSONObject): Boolean {
        val units = o.optJSONArray("units") ?: return false
        if (units.length() == 0) return false
        var sawEntry = false
        for (i in 0 until units.length()) {
            val u = units.optJSONObject(i) ?: continue
            if (u.optString("entry").isNotBlank()) sawEntry = true
            if (hasPlayable(u)) return false
        }
        return sawEntry
    }

    fun isLazyEntryText(text: String): Boolean = try {
        isLazyEntry(JSONObject(text.removePrefix("\uFEFF")))
    } catch (e: Exception) {
        false
    }

    /**
     * 把 entry.json 的 units 摘要逐个替换为按 entry 指针取回的完整单元 JSON。
     * 保留摘要字段作为兜底（旧单元 JSON 缺 title / index 时仍能显示）。
     * 任一单元拉取失败或缺少可播放轨道都会抛异常，调用方据此放弃本次导入，
     * 不能把半成品写进本地覆盖旧课程。
     */
    fun hydrateText(entryText: String, fetchUnit: (String) -> String): String {
        val entry = JSONObject(entryText.removePrefix("\uFEFF"))
        val units = entry.optJSONArray("units")
            ?: throw IllegalStateException("课程入口缺少 units")
        if (units.length() == 0) throw IllegalStateException("课程入口没有单元")
        val hydrated = JSONArray()
        for (i in 0 until units.length()) {
            val summary = units.optJSONObject(i) ?: continue
            val uid = summary.optString("id", "第 ${i + 1} 期")
            val unitUrl = summary.optString("entry").trim()
            val unit: JSONObject = if (unitUrl.startsWith("http://") || unitUrl.startsWith("https://")) {
                val raw = fetchUnit(unitUrl).removePrefix("\uFEFF")
                val fetched = try {
                    JSONObject(raw)
                } catch (e: Exception) {
                    throw IllegalStateException("单元 $uid 数据不是合法 JSON")
                }
                mergeSummary(summary, fetched)
            } else if (hasPlayable(summary)) {
                summary
            } else {
                throw IllegalStateException("单元 $uid 缺少入口地址")
            }
            if (!hasPlayable(unit)) {
                throw IllegalStateException("单元 $uid 缺少音频")
            }
            hydrated.put(unit)
        }
        if (hydrated.length() == 0) throw IllegalStateException("课程入口没有可用单元")
        entry.put("units", hydrated)
        return entry.toString()
    }

    private fun mergeSummary(summary: JSONObject, unit: JSONObject): JSONObject {
        val merged = JSONObject(summary.toString())
        val keys = unit.keys()
        while (keys.hasNext()) {
            val key = keys.next()
            merged.put(key, unit.get(key))
        }
        return merged
    }

    private fun hasPlayable(unit: JSONObject): Boolean {
        val audio = unit.optJSONArray("audio")
        if (audio != null) {
            for (i in 0 until audio.length()) {
                val track = audio.optJSONObject(i) ?: continue
                if (track.optString("url").isNotBlank()) return true
            }
        }
        val video = unit.optJSONObject("video")
        return video != null && (
            video.optString("url").isNotBlank() ||
                video.optString("embed").isNotBlank() ||
                video.optString("bvid").isNotBlank()
            )
    }
}
