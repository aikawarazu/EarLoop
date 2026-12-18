package com.lingua.app.data.store

import org.json.JSONObject
import org.junit.Assert.assertEquals
import org.junit.Assert.assertTrue
import org.junit.Test

class StoreJsonTest {

    @Test
    fun `playlist progress round trips with two scopes`() {
        val src = mapOf(
            "pl-100" to mapOf("nce1|u006" to 12, "nce1|u007" to 0),
            "pl:course-nce1" to mapOf("nce1|u008" to 4)
        )
        val o = JSONObject()
        writePlaylistProgress(o, src)
        assertEquals(src, readPlaylistProgress(o))
    }

    @Test
    fun `playlist last ref round trips across scopes`() {
        val src = mapOf(
            "pl:p1" to "nce1|u006",
            "pl:course-nce2" to "nce2|u003"
        )
        val o = JSONObject()
        writePlaylistLastRef(o, src)
        assertEquals(src, readPlaylistLastRef(o))
    }

    @Test
    fun `new fields fall back to defaults on old json`() {
        val o = JSONObject()
        assertTrue(readPlaylistProgress(o).isEmpty())
        assertTrue(readPlaylistLastRef(o).isEmpty())
        assertTrue(readHistory(o).isEmpty())
        assertTrue(readRecentHidden(o).isEmpty())
        assertTrue(readFeedbacks(o).isEmpty())
        assertTrue(readQueueRefs(o).isEmpty())
        assertTrue(readQueueStages(o).isEmpty())
        assertEquals(-1, o.optInt("queuePos", -1))
    }

    @Test
    fun `history keeps newest per course unit and sorts descending`() {
        val o = JSONObject().put(
            "history",
            org.json.JSONArray()
                .put(JSONObject().put("courseId", "nce1").put("unitId", "u006").put("at", 100L))
                .put(JSONObject().put("courseId", "nce1").put("unitId", "u006").put("at", 300L))
                .put(JSONObject().put("courseId", "nce1").put("unitId", "u007").put("at", 200L))
        )
        val read = readHistory(o)
        assertEquals(2, read.size)
        assertEquals(HistoryEntry("nce1", "u006", 300L), read[0])
        assertEquals(HistoryEntry("nce1", "u007", 200L), read[1])
    }

    @Test
    fun `touch history dedupes and caps at two hundred`() {
        var list = emptyList<HistoryEntry>()
        repeat(205) { i -> list = touchHistoryEntry(list, "nce1", "u00$i", 1_000L + i) }
        assertEquals(200, list.size)
        assertEquals("u00204", list.first().unitId)

        list = touchHistoryEntry(list, "nce1", "u00204", 9_999L)
        assertEquals(200, list.size)
        assertEquals(HistoryEntry("nce1", "u00204", 9_999L), list.first())
        assertEquals(1, list.count { it.unitId == "u00204" })
    }

    @Test
    fun `recent hidden round trips`() {
        val o = JSONObject()
        writeRecentHidden(o, setOf("nce1|u006", "nce1|u007"))
        assertEquals(setOf("nce1|u006", "nce1|u007"), readRecentHidden(o))
    }

    @Test
    fun `feedback round trips and upsert caps at two hundred`() {
        val o = JSONObject()
        writeFeedbacks(o, listOf(Feedback("fb-1", "文字", withDiag = false, status = "sent", reply = "收到")))
        val read = readFeedbacks(o)
        assertEquals(1, read.size)
        assertEquals("sent", read[0].status)
        assertEquals("收到", read[0].reply)

        var list = read
        repeat(205) { i -> list = upsertFeedback(list, Feedback("fb-$i", "内容 $i"), 2_000L + i) }
        assertEquals(200, list.size)
        list = upsertFeedback(list, Feedback("fb-204", "改过的"), 9_999L)
        assertEquals(200, list.size)
        assertEquals("改过的", list.last().text)
        assertEquals(1, list.count { it.id == "fb-204" })
    }

    @Test
    fun `queue refs round trip uses u s c keys`() {
        val refs = listOf(Ref("u006", -1, "nce1"), Ref("u007", 12, "nce1"))
        val o = JSONObject()
        writeQueueRefs(o, refs)
        writeQueueStages(o, listOf(0, -1))
        assertEquals(refs, readQueueRefs(o))
        assertEquals(listOf(0, -1), readQueueStages(o))
        val first = o.getJSONArray("queueRefs").getJSONObject(0)
        assertEquals("u006", first.getString("u"))
        assertEquals(-1, first.getInt("s"))
        assertEquals("nce1", first.getString("c"))
    }

    @Test
    fun `settings normalizers keep legal values and reject unknown ones`() {
        assertEquals("today", Settings.normalizeRecentRange(null))
        assertEquals("today", Settings.normalizeRecentRange("today"))
        assertEquals("yesterday", Settings.normalizeRecentRange("yesterday"))
        assertEquals("30", Settings.normalizeRecentRange("30"))
        assertEquals("today", Settings.normalizeRecentRange("999"))
        // 自定义最近 N 天：1..365 整数字符串合法，前导零规整，越界/非法回退 today
        assertEquals("1", Settings.normalizeRecentRange("1"))
        assertEquals("45", Settings.normalizeRecentRange("45"))
        assertEquals("365", Settings.normalizeRecentRange("365"))
        assertEquals("45", Settings.normalizeRecentRange("045"))
        assertEquals("45", Settings.normalizeRecentRange(" 45 "))
        assertEquals("today", Settings.normalizeRecentRange("0"))
        assertEquals("today", Settings.normalizeRecentRange("-3"))
        assertEquals("today", Settings.normalizeRecentRange("366"))
        assertEquals("today", Settings.normalizeRecentRange("abc"))
        assertEquals("both", Settings.normalizeSubtitleDisplay("en-zh"))
        assertEquals("zh", Settings.normalizeSubtitleDisplay("zh"))
        assertEquals("chapter", Settings.normalizeSkipMode("chapter"))
        assertEquals("sentence", Settings.normalizeSkipMode("lesson-loop"))
    }

    @Test
    fun `recent range settings round trip and migrate old data`() {
        val settings = Settings(recentRange = "45", recentCustomDays = 45)
        val o = JSONObject()
        writeRecentRangeSettings(o, settings)
        assertEquals("45" to 45, readRecentRangeSettings(o))

        // 老版本只存了 recentRange 数字档：自定义天数沿用该数字
        assertEquals("30" to 30, readRecentRangeSettings(JSONObject().put("recentRange", "30")))
        // 老版本只有 today：自定义天数回退默认 7 天
        assertEquals("today" to 7, readRecentRangeSettings(JSONObject()))
        assertEquals("today" to 7, readRecentRangeSettings(null))
        // 非数字档保留上次自定义天数并夹到 1..365
        assertEquals(
            "today" to 45,
            readRecentRangeSettings(JSONObject().put("recentRange", "today").put("recentCustomDays", 45))
        )
        assertEquals(
            "all" to 365,
            readRecentRangeSettings(JSONObject().put("recentRange", "all").put("recentCustomDays", 999))
        )
        assertEquals(
            "yesterday" to 1,
            readRecentRangeSettings(JSONObject().put("recentRange", "yesterday").put("recentCustomDays", 0))
        )
        // 非法 recentRange 回退 today，自定义天数仍保留并夹取
        assertEquals(
            "today" to 20,
            readRecentRangeSettings(JSONObject().put("recentRange", "999").put("recentCustomDays", 20))
        )
    }

    @Test
    fun `lesson loop mode is preserved and unknown values fall back to off`() {
        assertEquals("lesson", Settings.normalizeLoopMode("lesson"))
        assertEquals("off", Settings.normalizeLoopMode(null))
        assertEquals("off", Settings.normalizeLoopMode("legacy-repeat-one"))
        assertEquals("queue", Settings.normalizeLoopMode("queue"))
        assertEquals("chapter", Settings.normalizeLoopMode("chapter"))
    }
}
