package com.lingua.app

import com.lingua.app.data.plan.PlanTask
import com.lingua.app.data.store.Plan
import com.lingua.app.player.TimelineRequest
import com.lingua.app.ui.screens.TodayStartIntent
import com.lingua.app.ui.screens.initialAbRange
import com.lingua.app.ui.screens.listenDisplayName
import com.lingua.app.ui.screens.listenModeKey
import com.lingua.app.ui.screens.resolveLessonSwipe
import com.lingua.app.ui.screens.resolveTodayStartIntent
import com.lingua.app.ui.screens.sentenceNavigationTarget
import com.lingua.app.ui.screens.shouldExitAbRange
import com.lingua.app.ui.screens.abProgressFractions
import org.junit.Assert.assertEquals
import org.junit.Assert.assertNull
import org.junit.Test
import java.time.LocalDate

class PlayerInteractionTest {
    @Test
    fun `timeline requests reject stale course unit track or subtitle identities`() {
        val request = TimelineRequest("course", "u001", "track", "pack")
        org.junit.Assert.assertTrue(request.matches("course", "u001", "track", "pack"))
        org.junit.Assert.assertFalse(request.matches("other", "u001", "track", "pack"))
        org.junit.Assert.assertFalse(request.matches("course", "other", "track", "pack"))
        org.junit.Assert.assertFalse(request.matches("course", "u001", "other", "pack"))
        org.junit.Assert.assertFalse(request.matches("course", "u001", "track", "other"))
    }

    @Test
    fun `slow drag below threshold does not change lesson`() {
        assertNull(resolveLessonSwipe(-30f, 0f, 64f))
    }

    @Test
    fun `left swipe selects next lesson and right swipe selects previous lesson`() {
        assertEquals(1, resolveLessonSwipe(-80f, 0f, 64f))
        assertEquals(-1, resolveLessonSwipe(80f, 0f, 64f))
    }

    @Test
    fun `fast short fling changes lesson`() {
        assertEquals(1, resolveLessonSwipe(-20f, -1_500f, 64f))
    }

    @Test
    fun `lesson swipe does not depend on a sentence timeline`() {
        assertEquals(1, resolveLessonSwipe(-80f, 0f, 64f))
        assertNull(resolveLessonSwipe(-80f, 0f, 0f))
    }

    @Test
    fun `sentence navigation stops at timeline boundaries`() {
        assertEquals(2, sentenceNavigationTarget(1, 3, next = true))
        assertEquals(0, sentenceNavigationTarget(1, 3, next = false))
        assertNull(sentenceNavigationTarget(2, 3, next = true))
        assertNull(sentenceNavigationTarget(0, 3, next = false))
        assertNull(sentenceNavigationTarget(0, 0, next = true))
    }

    @Test
    fun `lesson loop shows up as single track in the listen sheet`() {
        assertEquals("lesson", listenModeKey("lesson", sentenceMode = false))
        assertEquals("lesson", listenModeKey("lesson", sentenceMode = true))
        assertEquals("单曲循环", listenDisplayName("lesson"))
        assertEquals("order", listenModeKey("off", sentenceMode = false))
        assertEquals("pause", listenModeKey("off", sentenceMode = true))
    }

    @Test
    fun `AB defaults to the current sentence boundaries`() {
        assertEquals(2_000L..4_500L, initialAbRange(3_000L, 20_000L, 2_000L, 4_500L))
    }

    @Test
    fun `AB fallback is a bounded range around playhead without subtitles`() {
        assertEquals(0L..8_000L, initialAbRange(1_000L, 20_000L))
        assertEquals(12_000L..20_000L, initialAbRange(19_000L, 20_000L))
        assertNull(initialAbRange(0L, 0L))
    }

    @Test
    fun `manual navigation outside AB exits the loop`() {
        assertEquals(true, shouldExitAbRange(4_000L, 2_000L, 3_000L))
        assertEquals(true, shouldExitAbRange(1_000L, 2_000L, 3_000L))
        assertEquals(false, shouldExitAbRange(2_000L, 2_000L, 3_000L))
        assertEquals(false, shouldExitAbRange(2_999L, 2_000L, 3_000L))
        assertEquals(true, shouldExitAbRange(3_000L, 2_000L, 3_000L))
        assertEquals(false, shouldExitAbRange(2_500L, -1L, -1L))
    }

    @Test
    fun `AB progress layers clamp played range at both endpoints`() {
        val layers = abProgressFractions(2_500L, 10_000L, 2_000L, 6_000L)!!
        assertEquals(0.2f, layers.start, 0.0001f)
        assertEquals(0.6f, layers.end, 0.0001f)
        assertEquals(0.125f, layers.played, 0.0001f)
        assertEquals(0f, abProgressFractions(1_000L, 10_000L, 2_000L, 6_000L)!!.played, 0.0001f)
        assertEquals(1f, abProgressFractions(8_000L, 10_000L, 2_000L, 6_000L)!!.played, 0.0001f)
        assertNull(abProgressFractions(2_500L, 0L, 2_000L, 6_000L))
    }

    private fun todayTask(courseId: String, unitId: String, stage: Int = 0) =
        PlanTask(LocalDate.parse("2026-12-10"), courseId, unitId, stage)

    @Test
    fun `finished today tasks still open the plan queue at the last played lesson`() {
        val first = todayTask("a", "u1")
        val second = todayTask("a", "u2")
        val plan = Plan(
            startDate = "2026-12-10",
            units = listOf("a|u1", "a|u2"),
            done = mapOf("a|u1|0" to 1L, "a|u2|0" to 1L)
        )
        val intent = resolveTodayStartIntent(
            listOf(first, second), plan, setOf("a"), "a", "u2"
        )
        check(intent is TodayStartIntent.PlanQueue) { "expected plan queue, got $intent" }
        assertEquals(listOf("a|u1", "a|u2"), intent.tasks.map { "${it.courseId}|${it.unitId}" })
        assertEquals(1, intent.startIndex)
    }

    @Test
    fun `finished today tasks without a resume anchor start at the first task`() {
        val task = todayTask("a", "u1")
        val plan = Plan(
            startDate = "2026-12-10",
            units = listOf("a|u1"),
            done = mapOf("a|u1|0" to 1L)
        )
        val intent = resolveTodayStartIntent(listOf(task), plan, setOf("a"), null, null)
        check(intent is TodayStartIntent.PlanQueue) { "expected plan queue, got $intent" }
        assertEquals(0, intent.startIndex)
    }

    @Test
    fun `empty today list with an installed course starts free playback`() {
        assertEquals(
            TodayStartIntent.FreePlay,
            resolveTodayStartIntent(emptyList(), Plan(), setOf("a"), null, null)
        )
    }

    @Test
    fun `tasks from missing courses fall back to the playable ones`() {
        val done = todayTask("a", "u1")
        val invalid = todayTask("gone", "u2")
        val plan = Plan(
            startDate = "2026-12-10",
            units = listOf("a|u1", "gone|u2"),
            done = mapOf("a|u1|0" to 1L)
        )
        val intent = resolveTodayStartIntent(
            listOf(done, invalid), plan, setOf("a"), null, null
        )
        check(intent is TodayStartIntent.PlanQueue) { "expected plan queue, got $intent" }
        assertEquals(listOf("a|u1"), intent.tasks.map { "${it.courseId}|${it.unitId}" })
        assertEquals(0, intent.startIndex)
    }

    @Test
    fun `unavailable course ids go to import instead of plan screen`() {
        val task = todayTask("gone", "u1")
        assertEquals(
            TodayStartIntent.ImportCourse,
            resolveTodayStartIntent(
                listOf(task), Plan(units = listOf("gone|u1")), emptySet(), null, null
            )
        )
    }

    @Test
    fun `plan queue skips invalid tasks and starts at first unfinished lesson`() {
        val invalid = todayTask("gone", "u0")
        val done = todayTask("a", "u1")
        val pending = todayTask("a", "u2")
        val plan = Plan(
            startDate = "2026-12-10",
            units = listOf("gone|u0", "a|u1", "a|u2"),
            done = mapOf("a|u1|0" to 1L)
        )
        val intent = resolveTodayStartIntent(
            listOf(invalid, done, pending),
            plan,
            setOf("a"),
            "a",
            "u1"
        )
        check(intent is TodayStartIntent.PlanQueue) { "expected plan queue, got $intent" }
        assertEquals(listOf("a|u1", "a|u2"), intent.tasks.map { "${it.courseId}|${it.unitId}" })
        assertEquals(1, intent.startIndex)
    }
}
