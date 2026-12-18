package com.lingua.app.data.plan

import com.lingua.app.data.store.Plan
import java.time.LocalDate

/** 一条计划任务：某天要听某一课的某一次（stage 0 = 首学，1..n = 第 n 次复习）。 */
data class PlanTask(
    val date: LocalDate,
    val courseId: String,
    val unitId: String,
    val stage: Int
) {
    val isNew: Boolean get() = stage == 0
}

data class PlanDay(val date: LocalDate, val tasks: List<PlanTask>) {
    val learnCount: Int get() = tasks.count { it.isNew }
    val reviewCount: Int get() = tasks.count { !it.isNew }
    val isEmpty: Boolean get() = tasks.isEmpty()
}

data class PlanStats(
    val totalUnits: Int,
    val totalTasks: Int,
    val doneTasks: Int,
    val learnDays: Int,
    val startDate: LocalDate,
    val endDate: LocalDate?,
    val todayTasks: List<PlanTask>,
    val overdue: List<PlanTask>,
    /** 合并逾期后超过 maxDaily 的部分：只顺延展示，不改动 build() 的日程。 */
    val deferred: List<PlanTask> = emptyList()
)

/** 复习强度预设：首次学完后第 N 天各复习一次。 */
data class IntervalPreset(val name: String, val desc: String, val intervals: List<Int>)

/**
 * 艾宾浩斯式排程。日程完全由纯函数推算，不落库，
 * 因此改参数只会影响「还没发生的安排」，不会破坏已记录的完成状态。
 */
object PlanEngine {
    val PRESETS = listOf(
        IntervalPreset("轻量", "1 / 3 / 7 天", listOf(1, 3, 7)),
        IntervalPreset("标准", "1 / 2 / 4 / 7 / 15 天", listOf(1, 2, 4, 7, 15)),
        IntervalPreset("强化", "1 / 2 / 4 / 7 / 15 / 30 天", listOf(1, 2, 4, 7, 15, 30))
    )

    fun parseDate(text: String?): LocalDate =
        runCatching { LocalDate.parse(text) }.getOrDefault(LocalDate.now())

    /** 提前学：日程整体前移一天，把「明天」的安排落到今天；done 与日期无关，不受影响。 */
    fun rollToNextDay(plan: Plan): Plan = plan.copy(
        startDate = parseDate(plan.startDate).minusDays(1).toString(),
        todayDate = "",
        todayTaskKeys = emptyList()
    )

    /** 多门课交错排：每天拿到的都是不同课程的内容，避免先啃完一门再换。 */
    fun interleave(courses: List<Pair<String, List<String>>>): List<String> {
        val out = mutableListOf<String>()
        val max = courses.maxOfOrNull { it.second.size } ?: 0
        for (i in 0 until max) {
            courses.forEach { (cid, units) ->
                units.getOrNull(i)?.let { out += "$cid|$it" }
            }
        }
        return out
    }

    fun splitKey(key: String): Pair<String, String>? {
        val i = key.indexOf('|')
        if (i <= 0 || i >= key.length - 1) return null
        return key.substring(0, i) to key.substring(i + 1)
    }

    fun build(plan: Plan): List<PlanDay> {
        if (plan.units.isEmpty()) return emptyList()
        val start = parseDate(plan.startDate)
        val perDay = plan.dailyNew.coerceAtLeast(1)
        val maxDaily = plan.maxDaily.coerceAtLeast(perDay)
        val intervals = plan.intervals.filter { it > 0 }.distinct().sorted()

        val learn = HashMap<LocalDate, MutableList<PlanTask>>()
        val review = HashMap<LocalDate, MutableList<PlanTask>>()
        var lastDate = start

        plan.units.forEachIndexed { i, key ->
            val (cid, uid) = splitKey(key) ?: return@forEachIndexed
            // 移出的单元仍占着位置：跳过它，后面的单元才不会整体前移。
            if (plan.isRemoved(cid, uid)) return@forEachIndexed
            val day = start.plusDays((i / perDay).toLong())
            learn.getOrPut(day) { mutableListOf() } += PlanTask(day, cid, uid, 0)
            intervals.forEachIndexed { k, gap ->
                val due = day.plusDays(gap.toLong())
                if (due.isAfter(lastDate)) lastDate = due
                review.getOrPut(due) { mutableListOf() } += PlanTask(due, cid, uid, k + 1)
            }
        }

        val result = mutableListOf<PlanDay>()
        val pending = mutableListOf<PlanTask>()
        var cursor = start
        var guard = 0
        while ((!cursor.isAfter(lastDate) || pending.isNotEmpty()) && guard++ < 6000) {
            val tasks = mutableListOf<PlanTask>()
            learn[cursor]?.let { tasks += it }
            tasks += pending
            pending.clear()
            review[cursor]?.let { tasks += it }
            val sorted = tasks.sortedBy { it.stage }
            if (sorted.size > maxDaily) {
                // 首学永不推迟（保证 perDay 节奏），只把超出的复习顺延到次日
                result += PlanDay(cursor, sorted.take(maxDaily))
                pending += sorted.drop(maxDaily).map { it.copy(date = cursor.plusDays(1)) }
            } else {
                result += PlanDay(cursor, sorted)
            }
            cursor = cursor.plusDays(1)
        }
        return result
    }

    fun today(plan: Plan, today: LocalDate = LocalDate.now()): List<PlanTask> =
        build(plan).firstOrNull { it.date == today }?.tasks.orEmpty()

    fun upcoming(plan: Plan, from: LocalDate, count: Int): List<PlanDay> {
        val all = build(plan)
        if (count <= 0) return emptyList()
        val byDate = all.associateBy { it.date }
        return (0 until count).map { d ->
            val date = from.plusDays(d.toLong())
            byDate[date] ?: PlanDay(date, emptyList())
        }
    }

    fun stats(plan: Plan, today: LocalDate = LocalDate.now()): PlanStats {
        val all = build(plan)
        val active = plan.activeUnits().size
        val totalTasks = active * (1 + plan.intervals.size)
        // 今天被跳过的项：今天不播、不算完成，也不算逾期（明天才会作为「补」项回来）。
        fun skippedToday(t: PlanTask) = plan.isSkippedOn(t.courseId, t.unitId, t.stage, today)
        val dueToday = all.firstOrNull { it.date == today }?.tasks.orEmpty()
        // overdue 保持原算法，兼容现有调用方（例如「积压 N 项」的统计）。
        val overdue = all
            .filter { it.date.isBefore(today) }
            .flatMap { it.tasks }
            .filterNot { plan.isDone(it.courseId, it.unitId, it.stage) }
            .filterNot { skippedToday(it) }
        // 当天已固定清单时直接按快照返回，听完只改 done，不再重排 / 补位。
        val byKey = all.flatMap { it.tasks }
            .associateBy { plan.taskKey(it.courseId, it.unitId, it.stage) }
        val snapshot = if (plan.todayDate == today.toString() && plan.todayTaskKeys.isNotEmpty()) {
            plan.todayTaskKeys.mapNotNull { byKey[it] }.filterNot { skippedToday(it) }
        } else null
        // 首次进入当天：逾期项并入今天，逾期最久的排最前；已完成的不再出现。
        // dueToday 也要过滤跳过：跳过「今天到期」的那条，它今天同样不该出现。
        val dynamic = (overdue + dueToday.filterNot {
            plan.isDone(it.courseId, it.unitId, it.stage)
        }).filterNot { skippedToday(it) }
            .sortedWith(compareBy<PlanTask> { it.date }.thenBy { it.stage })
        val max = plan.maxDaily.coerceAtLeast(1)
        val todayTasks = snapshot ?: dynamic.take(max)
        return PlanStats(
            totalUnits = active,
            totalTasks = totalTasks,
            doneTasks = plan.doneCount().coerceAtMost(totalTasks),
            // 首学天数按占位数算：移出课程不会让后面的单元前移，计划跨度不变。
            learnDays = if (plan.units.isEmpty()) 0 else (plan.units.size + plan.dailyNew - 1) / plan.dailyNew,
            startDate = parseDate(plan.startDate),
            endDate = all.lastOrNull { it.tasks.isNotEmpty() }?.date,
            todayTasks = todayTasks,
            overdue = overdue,
            deferred = dynamic.drop(max)
        )
    }

    /** 从今天起把 `count` 天铺成一行，用于首页 / 计划页的横向日程。 */
    fun calendar(plan: Plan, today: LocalDate = LocalDate.now(), count: Int = 7): List<PlanDay> =
        upcoming(plan, today, count)
}
