package com.lingua.app.player

import androidx.media3.common.Player
import com.lingua.app.data.store.HistoryEntry
import com.lingua.app.data.store.Ref
import com.lingua.app.data.store.Settings
import com.lingua.app.data.store.StoreState
import com.lingua.app.data.store.touchRecent
import com.lingua.app.ui.screens.formatRecentTime
import com.lingua.app.ui.screens.recentEmptyText
import com.lingua.app.ui.screens.recentEntriesForRange
import com.lingua.app.ui.screens.recentRangeCutoff
import com.lingua.app.ui.screens.recentRangeLabel
import com.lingua.app.ui.screens.recentWindowText
import com.lingua.app.ui.screens.visibleRecentEntries
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test
import java.time.LocalDate
import java.time.ZoneId

class PlaybackProgressTest {

    private val ref = Ref("u006", -1, "nce1")

    @Test
    fun `explicit segment in ref wins over every scope`() {
        val explicit = ref.copy(seg = 12)
        assertEquals(12, resolveStartSeg(explicit, "learn", "nce1", "u006", 3, 7))
        assertEquals(12, resolveStartSeg(explicit, "pl:p1", "nce1", "u006", 3, 7))
    }

    @Test
    fun `learn scope uses global progress only for the same course and unit`() {
        assertEquals(3, resolveStartSeg(ref, "learn", "nce1", "u006", 3, 7))
        assertEquals(0, resolveStartSeg(ref, "learn", "nce2", "u006", 3, 7))
        assertEquals(0, resolveStartSeg(ref, "learn", "nce1", "u007", 3, 7))
        assertEquals(0, resolveStartSeg(ref, "learn", null, null, 3, 7))
    }

    @Test
    fun `playlist scope uses its own progress and never inherits learn`() {
        assertEquals(7, resolveStartSeg(ref, "pl:p1", "nce1", "u006", 99, 7))
        assertEquals(0, resolveStartSeg(ref, "pl:p1", "nce1", "u006", 99, 0))
    }

    @Test
    fun `unknown scope starts from the first sentence`() {
        assertEquals(0, resolveStartSeg(ref, "", "nce1", "u006", 3, 7))
    }

    @Test
    fun `resume index finds the last played item in the list`() {
        val refs = listOf(
            Ref("u001", -1, "nce1"),
            Ref("u006", -1, "nce1"),
            Ref("u007", -1, "nce1")
        )
        // 上次播到 u006 → 从下标 1 续播，而不是回到 0
        assertEquals(1, resolveResumeIndex(refs, "nce1|u006", 0))
        assertEquals(2, resolveResumeIndex(refs, "nce1|u007", 0))
    }

    @Test
    fun `resume index falls back when no record or item removed`() {
        val refs = listOf(Ref("u001", -1, "nce1"), Ref("u006", -1, "nce1"))
        assertEquals(0, resolveResumeIndex(refs, null, 0))
        assertEquals(0, resolveResumeIndex(refs, "", 0))
        // 记录的条目已被移出列表 → 回退到调用方给的起点
        assertEquals(0, resolveResumeIndex(refs, "nce1|u999", 0))
    }

    @Test
    fun `ended tail is only a fallback for looping modes`() {
        assertFalse(shouldUseEndedTail(false, Player.STATE_ENDED, true))
        assertTrue(shouldUseEndedTail(true, Player.STATE_ENDED, true))
        assertFalse(shouldUseEndedTail(true, Player.STATE_ENDED, false))
        assertFalse(shouldUseEndedTail(true, Player.STATE_READY, true))
    }

    @Test
    fun `stale seek does not resume an ended lesson`() {
        assertTrue(shouldResumeAfterSeek(true, Player.STATE_READY))
        assertFalse(shouldResumeAfterSeek(true, Player.STATE_ENDED))
        assertFalse(shouldResumeAfterSeek(false, Player.STATE_READY))
    }

    @Test
    fun `queue loop only wraps after the last item`() {
        assertFalse(shouldLoopQueueAtEnd("queue", true, true))
        assertTrue(shouldLoopQueueAtEnd("queue", true, false))
        assertFalse(shouldLoopQueueAtEnd("queue", false, false))
        assertFalse(shouldLoopQueueAtEnd("off", true, false))
    }

    @Test
    fun `same unit after finishing restarts from first sentence`() {
        assertTrue(
            shouldRestartFromBeginning(true, "nce1", "u006", "nce1", "u006")
        )
        assertFalse(
            shouldRestartFromBeginning(true, "nce1", "u006", "nce1", "u007")
        )
        assertFalse(
            shouldRestartFromBeginning(false, "nce1", "u006", "nce1", "u006")
        )
    }

    @Test
    fun `playing a unit records it at the top of recent history`() {
        val old = listOf(HistoryEntry("nce1", "u006", 100L), HistoryEntry("nce1", "u007", 200L))
        val (history, hidden) = touchRecent(old, emptySet(), "nce1", "u006", 300L)
        assertEquals(
            listOf(HistoryEntry("nce1", "u006", 300L), HistoryEntry("nce1", "u007", 200L)),
            history
        )
        assertTrue(hidden.isEmpty())
    }

    @Test
    fun `playing a hidden unit restores it to recent`() {
        val hidden = setOf("nce1|u006", "nce2|u008")
        val (_, nextHidden) = touchRecent(emptyList(), hidden, "nce1", "u006", 300L)
        assertEquals(setOf("nce2|u008"), nextHidden)
    }

    @Test
    fun `blank ids do not touch recent history or hidden set`() {
        val old = listOf(HistoryEntry("nce1", "u006", 100L))
        val hidden = setOf("nce1|u006")
        val (history, nextHidden) = touchRecent(old, hidden, "", "u006", 300L)
        assertEquals(old, history)
        assertEquals(hidden, nextHidden)
    }

    @Test
    fun `recent history keeps at most 200 entries`() {
        val old = (0 until 200).map { HistoryEntry("c", "u$it", it.toLong()) }
        val (history, _) = touchRecent(old, emptySet(), "c", "new", 300L)
        assertEquals(200, history.size)
        assertEquals("new", history.first().unitId)
    }

    @Test
    fun `recent range labels and cutoffs match natural days`() {
        val today = LocalDate.of(2026, 12, 10)
        assertEquals("今日", recentRangeLabel("today"))
        assertEquals("昨日", recentRangeLabel("yesterday"))
        assertEquals("最近 30 天", recentRangeLabel("30"))
        assertEquals("全部", recentRangeLabel("all"))
        assertEquals(today, recentRangeCutoff("today", today))
        assertEquals(today.minusDays(1), recentRangeCutoff("yesterday", today))
        assertEquals(today.minusDays(2), recentRangeCutoff("3", today))
        assertEquals(today.minusDays(29), recentRangeCutoff("30", today))
        assertEquals(null, recentRangeCutoff("all", today))
    }

    @Test
    fun `custom recent N days labels cutoffs and boundaries work for any n`() {
        val today = LocalDate.of(2026, 12, 10)
        assertEquals("最近 1 天", recentRangeLabel("1"))
        assertEquals("最近 2 天", recentRangeLabel("2"))
        assertEquals("最近 45 天", recentRangeLabel("45"))
        assertEquals("最近 365 天", recentRangeLabel("365"))
        // 非法 / 越界数字按 today 处理，不出现「最近 999 天」
        assertEquals("今日", recentRangeLabel("999"))
        assertEquals(today, recentRangeCutoff("1", today))
        assertEquals(today.minusDays(1), recentRangeCutoff("2", today))
        assertEquals(today.minusDays(44), recentRangeCutoff("45", today))
        assertEquals(today.minusDays(364), recentRangeCutoff("365", today))

        fun at(d: LocalDate) = d.atTime(9, 0).atZone(ZoneId.systemDefault()).toInstant().toEpochMilli()
        val history = listOf(
            HistoryEntry("c", "today", at(today)),
            HistoryEntry("c", "day2", at(today.minusDays(1))),
            HistoryEntry("c", "day11", at(today.minusDays(10))),
            HistoryEntry("c", "day12", at(today.minusDays(11))),
            HistoryEntry("c", "hidden", at(today))
        )
        val store = StoreState(
            settings = Settings(recentRange = "11"),
            history = history,
            recentHidden = setOf("c|hidden")
        )
        // 最近 11 天含今天 = today 与 today-(10)；today-(11) 不进，隐藏项不进
        assertEquals(
            listOf("today", "day2", "day11"),
            recentEntriesForRange(store, "11", today).map { it.unitId }
        )
        // 最近 1 天 == 今天
        assertEquals(
            listOf("today"),
            recentEntriesForRange(store, "1", today).map { it.unitId }
        )
        // 最近 2 天 == 今天 + 昨天
        assertEquals(
            listOf("today", "day2"),
            recentEntriesForRange(store, "2", today).map { it.unitId }
        )
        // 最近 365 天覆盖全部可见历史
        assertEquals(
            listOf("today", "day2", "day11", "day12"),
            recentEntriesForRange(store, "365", today).map { it.unitId }
        )
        // 全部不过滤时间
        assertEquals(4, recentEntriesForRange(store, "all", today).size)
        // 昨日仍然只包含昨天那一天
        assertEquals(
            listOf("day2"),
            recentEntriesForRange(store, "yesterday", today).map { it.unitId }
        )
    }

    @Test
    fun `recent window text shows single day range and cross year dates`() {
        val today = LocalDate.of(2026, 12, 10)
        assertEquals("今天 · 12月10日", recentWindowText(1, today))
        assertEquals("12月1日 – 12月10日 · 含今天", recentWindowText(10, today))
        assertEquals("10月7日 – 12月10日 · 含今天", recentWindowText(65, today))
        val jan3 = LocalDate.of(2026, 1, 3)
        assertEquals("2025年12月30日 – 2026年1月3日 · 含今天", recentWindowText(5, jan3))
        assertEquals("今天 · 1月3日", recentWindowText(1, jan3))
    }

    @Test
    fun `recent empty text matches the selected range`() {
        assertEquals("今天没听过", recentEmptyText("today"))
        assertEquals("昨天没有播放记录", recentEmptyText("yesterday"))
        assertEquals("还没有播放记录", recentEmptyText("all"))
        assertEquals("最近 45 天没有播放记录", recentEmptyText("45"))
        assertEquals("最近 1 天没有播放记录", recentEmptyText("1"))
    }

    @Test
    fun `yesterday range excludes what was played today`() {
        val today = LocalDate.now()
        fun at(d: LocalDate) = d.atTime(10, 0).atZone(ZoneId.systemDefault()).toInstant().toEpochMilli()
        val todayEntry = HistoryEntry("c", "today", at(today))
        val yesterdayEntry = HistoryEntry("c", "yesterday", at(today.minusDays(1)))
        val olderEntry = HistoryEntry("c", "older", at(today.minusDays(2)))
        val history = listOf(todayEntry, yesterdayEntry, olderEntry)

        val yesterday = StoreState(
            settings = Settings(recentRange = "yesterday"),
            history = history
        )
        assertEquals(listOf(yesterdayEntry), visibleRecentEntries(yesterday))

        val todayOnly = yesterday.copy(settings = Settings(recentRange = "today"))
        assertEquals(listOf(todayEntry), visibleRecentEntries(todayOnly))
    }

    @Test
    fun `visible recent entries follows custom N days saved in settings`() {
        val today = LocalDate.now()
        fun at(daysAgo: Long) = today.minusDays(daysAgo).atTime(10, 0)
            .atZone(ZoneId.systemDefault()).toInstant().toEpochMilli()
        val history = listOf(
            HistoryEntry("c", "today", at(0)),
            HistoryEntry("c", "d4", at(4)),
            HistoryEntry("c", "d5", at(5)),
            HistoryEntry("c", "d10", at(10)),
            HistoryEntry("c", "hidden", at(1))
        )
        val fiveDays = StoreState(
            settings = Settings(recentRange = "5", recentCustomDays = 5),
            history = history,
            recentHidden = setOf("c|hidden")
        )
        // 最近 5 天含今天：0..4 天前进入；5 天前及更早不进；隐藏项不进
        val visible = visibleRecentEntries(fiveDays)
        assertEquals(listOf("today", "d4"), visible.map { it.unitId })
        assertFalse(visible.any { it.unitId == "hidden" })
        // 同一条老记录在最近 11 天里会出现
        val elevenDays = fiveDays.copy(settings = Settings(recentRange = "11"))
        assertTrue(visibleRecentEntries(elevenDays).any { it.unitId == "d10" })
        assertFalse(visibleRecentEntries(elevenDays).any { it.unitId == "hidden" })
    }

    @Test
    fun `recent time is friendly for today yesterday and older days`() {
        val now = LocalDate.of(2026, 12, 10)
        fun at(d: LocalDate) = d.atTime(14, 5).atZone(ZoneId.systemDefault()).toInstant().toEpochMilli()
        assertEquals("今天 14:05", formatRecentTime(at(now), now))
        assertEquals("昨天 14:05", formatRecentTime(at(now.minusDays(1)), now))
        assertEquals("12月8日 14:05", formatRecentTime(at(now.minusDays(2)), now))
    }

    @Test
    fun `queue loop without explicit queue advances lesson instead of replaying it`() {
        assertEquals(
            EndOfLessonAction.NEXT_LESSON,
            endOfLessonAction("queue", hasQueue = false, hasNextInQueue = false, sentenceMode = false, hasSegments = false)
        )
        assertEquals(
            EndOfLessonAction.RESTART_LESSON,
            endOfLessonAction("lesson", hasQueue = false, hasNextInQueue = false, sentenceMode = false, hasSegments = false)
        )
        assertEquals(
            EndOfLessonAction.NEXT_QUEUE_ITEM,
            endOfLessonAction("queue", hasQueue = true, hasNextInQueue = true, sentenceMode = false, hasSegments = false)
        )
        assertEquals(
            EndOfLessonAction.LOOP_QUEUE,
            endOfLessonAction("queue", hasQueue = true, hasNextInQueue = false, sentenceMode = false, hasSegments = false)
        )
        assertEquals(
            EndOfLessonAction.BOUNDARY,
            endOfLessonAction("off", hasQueue = true, hasNextInQueue = false, sentenceMode = false, hasSegments = false)
        )
        assertEquals(
            EndOfLessonAction.NEXT_LESSON,
            endOfLessonAction("off", hasQueue = false, hasNextInQueue = false, sentenceMode = false, hasSegments = false)
        )
        assertEquals(
            EndOfLessonAction.NONE,
            endOfLessonAction("sentence", hasQueue = false, hasNextInQueue = false, sentenceMode = true, hasSegments = true)
        )
    }
}
