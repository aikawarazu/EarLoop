package com.lingua.app

import com.lingua.app.data.plan.PlanEngine
import com.lingua.app.data.store.Plan
import com.lingua.app.data.store.Skipped
import org.junit.Assert.assertEquals
import org.junit.Assert.assertTrue
import org.junit.Test
import java.time.LocalDate
import java.time.ZoneId

class PlanEngineTest {

    private fun make(
        units: List<String>,
        dailyNew: Int = 1,
        intervals: List<Int> = listOf(1, 2),
        maxDaily: Int = 20
    ) = Plan(
        startDate = "2026-01-01",
        dailyNew = dailyNew,
        intervals = intervals,
        maxDaily = maxDaily,
        units = units
    )

    @Test
    fun newLessonsFollowDailyPace() {
        val plan = make(listOf("a|u1", "a|u2", "a|u3"), dailyNew = 2)
        val days = PlanEngine.build(plan)
        val day1 = days.first { it.date == LocalDate.parse("2026-01-01") }
        val day2 = days.first { it.date == LocalDate.parse("2026-01-02") }
        assertEquals(2, day1.tasks.count { it.isNew })
        assertEquals(1, day2.tasks.count { it.isNew })
        assertEquals("u3", day2.tasks.first { it.isNew }.unitId)
    }

    @Test
    fun reviewsAreScheduledByInterval() {
        val plan = make(listOf("a|u1"), dailyNew = 1, intervals = listOf(1, 2))
        val days = PlanEngine.build(plan)
        fun stages(date: String) = days.first { it.date == LocalDate.parse(date) }
            .tasks.map { it.stage }.sorted()

        assertEquals(listOf(0), stages("2026-01-01"))
        assertEquals(listOf(1), stages("2026-01-02"))
        assertEquals(listOf(2), stages("2026-01-03"))
    }

    @Test
    fun overflowPushesReviewsToNextDay() {
        // 第二天同时有「新首学 + 前一天复习」，超过上限时只推迟复习
        val units = (1..12).map { "a|u$it" }
        val plan = make(units, dailyNew = 6, intervals = listOf(1), maxDaily = 7)
        val days = PlanEngine.build(plan)
        days.forEach { day ->
            assertTrue("单日任务不应超过上限: ${day.date} = ${day.tasks.size}", day.tasks.size <= 7)
        }
        val total = days.sumOf { it.tasks.size }
        assertEquals(24, total) // 12 首学 + 12 复习，一条都不能丢
    }

    @Test
    fun allReviewsAreKeptWhenOverflowHappens() {
        val units = (1..10).map { "a|u$it" }
        val plan = make(units, dailyNew = 10, intervals = listOf(1, 3), maxDaily = 6)
        val days = PlanEngine.build(plan)
        val stages = days.flatMap { it.tasks }
        assertEquals(10, stages.count { it.stage == 0 })
        assertEquals(10, stages.count { it.stage == 1 })
        assertEquals(10, stages.count { it.stage == 2 })
    }

    @Test
    fun interleaveAlternatesCourses() {
        val merged = PlanEngine.interleave(
            listOf(
                "nce" to listOf("u1", "u2", "u3"),
                "cbe" to listOf("u1")
            )
        )
        assertEquals(listOf("nce|u1", "cbe|u1", "nce|u2", "nce|u3"), merged)
    }

    @Test
    fun statsCountDoneAndOverdue() {
        val plan = make(listOf("a|u1", "a|u2"), dailyNew = 1, intervals = listOf(1))
        val today = LocalDate.parse("2026-01-03")
        val done = plan.copy(
            done = mapOf(
                plan.taskKey("a", "u1", 0) to 1L,
                plan.taskKey("a", "u1", 1) to 2L,
                plan.taskKey("a", "u2", 0) to 3L
            )
        )
        val stats = PlanEngine.stats(done, today)
        assertEquals(2, stats.totalUnits)
        assertEquals(4, stats.totalTasks)
        assertEquals(3, stats.doneTasks)
        // 1/3 是 u2 的首学日，课程还在
        assertEquals(1, stats.todayTasks.size)
        // 过去两天都已标记完成，没有积压
        assertEquals(0, stats.overdue.size)
        assertEquals(LocalDate.parse("2026-01-03"), stats.endDate)
    }

    @Test
    fun overdueCollectsUnfinishedPastTasks() {
        val plan = make(listOf("a|u1"), dailyNew = 1, intervals = listOf(1))
        val stats = PlanEngine.stats(plan, LocalDate.parse("2026-01-05"))
        assertEquals(2, stats.overdue.size)
    }

    @Test
    fun emptyPlanProducesNothing() {
        assertEquals(0, PlanEngine.build(make(emptyList())).size)
        assertEquals(0, PlanEngine.stats(make(emptyList())).totalUnits)
    }

    @Test
    fun unfinishedPastTasksAreMergedIntoToday() {
        val plan = make(listOf("a|u1"), dailyNew = 1, intervals = listOf(1))
        val stats = PlanEngine.stats(plan, LocalDate.parse("2026-01-03"))
        assertEquals(2, stats.todayTasks.size)
        assertTrue(stats.todayTasks.all { it.date.isBefore(LocalDate.parse("2026-01-03")) })
        assertTrue(stats.deferred.isEmpty())
    }

    @Test
    fun mergedTasksAreCappedAndTheRestIsDeferred() {
        val plan = make(listOf("a|u1"), dailyNew = 1, intervals = listOf(1), maxDaily = 1)
        val stats = PlanEngine.stats(plan, LocalDate.parse("2026-01-03"))
        assertEquals(1, stats.todayTasks.size)
        assertEquals(1, stats.deferred.size)
    }

    @Test
    fun finishedTasksAreNotInTodayList() {
        val plan = make(listOf("a|u1"), dailyNew = 1, intervals = emptyList())
            .copy(done = mapOf("a|u1|0" to 1L))
        val stats = PlanEngine.stats(plan, LocalDate.parse("2026-01-01"))
        assertTrue(stats.todayTasks.isEmpty())
    }

    @Test
    fun dailySnapshotDoesNotReflowAfterCompletion() {
        val day = LocalDate.parse("2026-01-01")
        val base = make(listOf("a|u1", "a|u2"), dailyNew = 1, intervals = emptyList())
        val initialKeys = PlanEngine.stats(base, day).todayTasks.map {
            base.taskKey(it.courseId, it.unitId, it.stage)
        }
        val snapshotted = base.copy(
            todayDate = day.toString(),
            todayTaskKeys = initialKeys,
            done = mapOf(initialKeys.first() to 1L)
        )
        val stats = PlanEngine.stats(snapshotted, day)
        assertEquals(
            initialKeys,
            stats.todayTasks.map { snapshotted.taskKey(it.courseId, it.unitId, it.stage) }
        )
    }

    @Test
    fun rollToNextDayPullsTomorrowIntoToday() {
        val base = make(listOf("a|u1"), dailyNew = 1, intervals = listOf(1, 2))
        val done = base.copy(
            done = mapOf(
                base.taskKey("a", "u1", 0) to 1L,
                base.taskKey("a", "u1", 1) to 2L
            )
        )
        val rolled = PlanEngine.rollToNextDay(done)
        assertEquals("2025-12-31", rolled.startDate)
        assertEquals("", rolled.todayDate)
        assertTrue(rolled.todayTaskKeys.isEmpty())
        val tasks = PlanEngine.stats(rolled, LocalDate.parse("2026-01-02")).todayTasks
        assertEquals(1, tasks.size)
        assertEquals(2, tasks.first().stage)
        assertEquals(2, rolled.doneCount())
    }

    @Test
    fun rollToNextDayCarriesUnfinishedAsOverdue() {
        val base = make(listOf("a|u1"), dailyNew = 1, intervals = listOf(1, 2))
        val rolled = PlanEngine.rollToNextDay(
            base.copy(done = mapOf(base.taskKey("a", "u1", 0) to 1L))
        )
        val today = LocalDate.parse("2026-01-02")
        val tasks = PlanEngine.stats(rolled, today).todayTasks
        assertTrue(tasks.any { it.stage == 1 && it.date.isBefore(today) })
        assertTrue(tasks.any { it.stage == 2 && it.date == today })
    }

    @Test
    fun repeatedRollAdvancesMultipleDays() {
        val base = make(listOf("a|u1"), dailyNew = 1, intervals = listOf(1, 2))
        val twice = PlanEngine.rollToNextDay(PlanEngine.rollToNextDay(base))
        assertEquals("2025-12-30", twice.startDate)
    }

    private fun atNoon(date: String): Long =
        LocalDate.parse(date).atTime(12, 0).atZone(ZoneId.systemDefault()).toInstant().toEpochMilli()

    @Test
    fun removedUnitKeepsItsSlotSoLaterUnitsDoNotShift() {
        val plan = make(listOf("a|u1", "a|u2", "a|u3"), dailyNew = 1, intervals = listOf(1))
            .copy(removed = setOf("a|u2"))
        val days = PlanEngine.build(plan)
        fun newUnits(date: String) = days.first { it.date == LocalDate.parse(date) }
            .tasks.filter { it.stage == 0 }.map { it.unitId }
        assertEquals(listOf("u1"), newUnits("2026-01-01"))
        assertEquals(emptyList<String>(), newUnits("2026-01-02"))
        // u2 仍占着第 2 天，u3 没有被提前
        assertEquals(listOf("u3"), newUnits("2026-01-03"))
    }

    @Test
    fun removedUnitsAreNotCounted() {
        val plan = make(listOf("a|u1", "a|u2"), dailyNew = 1, intervals = listOf(1))
            .copy(removed = setOf("a|u2"))
        val stats = PlanEngine.stats(plan, LocalDate.parse("2026-01-01"))
        assertEquals(1, stats.totalUnits)
        assertEquals(2, stats.totalTasks)
        assertEquals(2, plan.totalTasks())
    }

    @Test
    fun skippedTaskLeavesTodayAndOverdue() {
        val plan = make(listOf("a|u1"), dailyNew = 1, intervals = listOf(1))
        val today = LocalDate.parse("2026-01-03")
        assertEquals(2, PlanEngine.stats(plan, today).todayTasks.size)

        val skipped = plan.copy(
            skipped = mapOf(plan.taskKey("a", "u1", 0) to Skipped(atNoon("2026-01-03"), true))
        )
        val stats = PlanEngine.stats(skipped, today)
        assertEquals(1, stats.todayTasks.size)
        // 被跳过的那条不再算逾期；另一条逾期（复习）还在
        assertEquals(1, stats.overdue.size)
    }

    @Test
    fun unskipBringsTaskBack() {
        val plan = make(listOf("a|u1"), dailyNew = 1, intervals = listOf(1))
        val today = LocalDate.parse("2026-01-03")
        val unskipped = plan.copy(
            skipped = mapOf(plan.taskKey("a", "u1", 0) to Skipped(atNoon("2026-01-03"), false))
        )
        assertEquals(2, PlanEngine.stats(unskipped, today).todayTasks.size)
    }

    @Test
    fun skippedTaskComesBackTomorrowAsOverdue() {
        val plan = make(listOf("a|u1"), dailyNew = 1, intervals = listOf(1))
        val skipped = plan.copy(
            skipped = mapOf(plan.taskKey("a", "u1", 0) to Skipped(atNoon("2026-01-03"), true))
        )
        // 跳过只对当天生效：第二天它作为逾期项重新出现
        val tomorrow = PlanEngine.stats(skipped, LocalDate.parse("2026-01-04"))
        assertEquals(2, tomorrow.overdue.size)
        assertEquals(2, tomorrow.todayTasks.size)
    }

    @Test
    fun skippedTaskStaysVisibleInSnapshotButIsFiltered() {
        val plan = make(listOf("a|u1", "a|u2"), dailyNew = 2, intervals = emptyList())
        val today = LocalDate.parse("2026-01-01")
        val keys = PlanEngine.stats(plan, today).todayTasks.map {
            plan.taskKey(it.courseId, it.unitId, it.stage)
        }
        val snapshotted = plan.copy(
            todayDate = today.toString(),
            todayTaskKeys = keys,
            skipped = mapOf(keys.first() to Skipped(atNoon("2026-01-01"), true))
        )
        val stats = PlanEngine.stats(snapshotted, today)
        assertEquals(1, stats.todayTasks.size)
        // 撤销之后这一项立刻回到今天的清单
        val restored = snapshotted.copy(
            skipped = mapOf(keys.first() to Skipped(atNoon("2026-01-01"), false))
        )
        assertEquals(2, PlanEngine.stats(restored, today).todayTasks.size)
    }
}
