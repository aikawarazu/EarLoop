package com.lingua.app.ui.screens

import androidx.compose.foundation.ExperimentalFoundationApi
import androidx.compose.foundation.background
import androidx.compose.foundation.clickable
import androidx.compose.foundation.combinedClickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.PaddingValues
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.lazy.LazyRow
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.verticalScroll
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.filled.Add
import androidx.compose.material.icons.filled.CheckCircle
import androidx.compose.material.icons.filled.PlayArrow
import androidx.compose.material.icons.filled.RadioButtonUnchecked
import androidx.compose.material.icons.filled.Remove
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.Button
import androidx.compose.material3.DropdownMenu
import androidx.compose.material3.DropdownMenuItem
import androidx.compose.material3.ExperimentalMaterial3Api
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.LinearProgressIndicator
import androidx.compose.material3.Slider
import androidx.compose.material3.SwipeToDismissBox
import androidx.compose.material3.SwipeToDismissBoxValue
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.material3.rememberSwipeToDismissBoxState
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.collectAsState
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableIntStateOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberUpdatedState
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextDecoration
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import com.lingua.app.data.course.CourseEntry
import com.lingua.app.data.plan.PlanDay
import com.lingua.app.data.plan.PlanEngine
import com.lingua.app.data.plan.PlanTask
import com.lingua.app.data.store.AppGraph
import com.lingua.app.data.store.Plan
import com.lingua.app.data.store.StoreState
import com.lingua.app.player.PlayerApi
import com.lingua.app.ui.NavState
import com.lingua.app.ui.PageHeader
import com.lingua.app.ui.SectionLabel
import com.lingua.app.ui.SmallPill
import com.lingua.app.ui.SoftCard
import com.lingua.app.ui.UiToast
import com.lingua.app.ui.theme.Brand
import com.lingua.app.ui.theme.InkMuted
import com.lingua.app.ui.theme.InkPrimary
import java.time.LocalDate
import java.time.format.DateTimeFormatter

private val MD = DateTimeFormatter.ofPattern("M月d日")
private val WEEK_CN = listOf("一", "二", "三", "四", "五", "六", "日")

/** 计划里的一门课：还在排的 / 整门被移出的。 */
private data class PlanCourse(
    val id: String,
    val title: String,
    val units: Int,
    val doneUnits: Int,
    val removed: Boolean
)

private fun planCourses(plan: Plan, entries: List<CourseEntry>): List<PlanCourse> {
    val titles = entries.associate { it.id to it.title }
    return plan.units.groupBy { it.substringBefore('|') }.map { (cid, keys) ->
        val active = keys.filterNot { it in plan.removed }
        PlanCourse(
            id = cid,
            title = titles[cid] ?: cid,
            units = active.size,
            doneUnits = active.count { plan.done.containsKey("$it|0") },
            removed = active.isEmpty()
        )
    }
}

/**
 * 今天被跳过的任务。引擎会把它们从今日清单里滤掉（不播、不算逾期），
 * 但列表里得留着（灰掉）才有机会撤销，所以单独取出来画。
 */
private fun skippedTodayTasks(plan: Plan, today: LocalDate): List<PlanTask> {
    val byKey = PlanEngine.build(plan).flatMap { it.tasks }
        .associateBy { plan.taskKey(it.courseId, it.unitId, it.stage) }
    return plan.skippedKeysOn(today).mapNotNull { byKey[it] }
}

@OptIn(ExperimentalMaterial3Api::class)
@Composable
fun PlanScreen(nav: NavState, store: StoreState) {
    val today = LocalDate.now()
    val plan = store.plan
    var confirmReset by remember { mutableStateOf(false) }
    var showAdjust by remember { mutableStateOf(false) }
    var showAddCourse by remember { mutableStateOf(false) }
    var confirmRemove by remember { mutableStateOf<PlanCourse?>(null) }
    var adjDailyNew by remember { mutableIntStateOf(3) }
    var adjMaxDaily by remember { mutableIntStateOf(12) }
    var adjPreset by remember { mutableIntStateOf(0) }

    val listRev by AppGraph.registry.listRevision.collectAsState()
    val entries = remember(listRev) { AppGraph.registry.all() }

    Column(Modifier.fillMaxSize()) {
        PageHeader(
            title = "学习计划",
            subtitle = if (plan == null) null else "已完成 ${plan.doneCount()} / ${plan.totalTasks()} 项",
            actions = {
                if (plan != null) {
                    TextButton(onClick = {
                        adjDailyNew = plan.dailyNew
                        adjMaxDaily = plan.maxDaily
                        adjPreset = PlanEngine.PRESETS
                            .indexOfFirst { it.intervals == plan.intervals }
                            .coerceAtLeast(0)
                        showAdjust = true
                    }) { Text("调整", fontSize = 12.sp) }
                    TextButton(onClick = { confirmReset = true }) { Text("重新制定", fontSize = 12.sp) }
                }
            }
        )

        if (plan == null) {
            PlanBuilder(nav, store)
        } else {
            LaunchedEffect(plan, today) { AppGraph.store.ensureTodayPlan(today) }
            val stats = remember(plan, today) { PlanEngine.stats(plan, today) }
            val calendar = remember(plan, today) { PlanEngine.calendar(plan, today, 7) }
            val courses = remember(plan, entries) { planCourses(plan, entries) }
            val skippedToday = remember(plan, today) { skippedTodayTasks(plan, today) }
            var selectedDate by remember { mutableStateOf(today) }

            Column(
                Modifier
                    .fillMaxSize()
                    .verticalScroll(rememberScrollState())
                    .padding(bottom = 24.dp)
            ) {
                // 概览
                SoftCard(Modifier.padding(horizontal = 20.dp)) {
                    val tasks = stats.totalTasks.coerceAtLeast(1)
                    Text(
                        "整体进度 ${stats.doneTasks} / ${stats.totalTasks}",
                        fontSize = 13.sp,
                        fontWeight = FontWeight.SemiBold,
                        color = InkPrimary
                    )
                    Spacer(Modifier.height(8.dp))
                    LinearProgressIndicator(
                        progress = { (stats.doneTasks.toFloat() / tasks).coerceIn(0f, 1f) },
                        color = Brand,
                        trackColor = Color(0xFFECEEF5),
                        modifier = Modifier.fillMaxWidth().height(6.dp)
                    )
                    Spacer(Modifier.height(12.dp))
                    Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.SpaceBetween) {
                        MiniStat("课程", "${stats.totalUnits} 课")
                        MiniStat("首学天数", "${stats.learnDays} 天")
                        MiniStat("每天新学", "${plan.dailyNew} 课")
                        MiniStat("结束于", stats.endDate?.format(MD) ?: "—")
                    }
                    Spacer(Modifier.height(14.dp))
                    Row(verticalAlignment = Alignment.CenterVertically) {
                        Text("每日目标", fontSize = 13.sp, fontWeight = FontWeight.Medium)
                        Spacer(Modifier.width(12.dp))
                        Slider(
                            value = store.settings.goalMinutes.toFloat(),
                            onValueChange = { v ->
                                AppGraph.store.setSettings(
                                    store.settings.copy(goalMinutes = v.toInt().coerceIn(5, 60))
                                )
                            },
                            valueRange = 5f..60f,
                            steps = 10,
                            modifier = Modifier.weight(1f)
                        )
                        Text(
                            "${store.settings.goalMinutes} 分钟",
                            fontSize = 12.sp,
                            color = InkMuted,
                            modifier = Modifier.width(56.dp)
                        )
                    }
                }

                Spacer(Modifier.height(14.dp))

                // 今日
                val todayPending = stats.todayTasks.filterNot {
                    plan.isDone(it.courseId, it.unitId, it.stage)
                }
                val backCount = stats.todayTasks.count { it.date.isBefore(today) }
                SoftCard(Modifier.padding(horizontal = 20.dp)) {
                    Row(verticalAlignment = Alignment.CenterVertically) {
                        Column(Modifier.weight(1f)) {
                            Text("今日任务", fontSize = 15.sp, fontWeight = FontWeight.SemiBold)
                            Text(
                                if (todayPending.isEmpty() && stats.todayTasks.isNotEmpty()) "今天的任务都完成了"
                                else if (stats.todayTasks.isEmpty()) "今天没有安排"
                                else "${todayPending.size} 项待听",
                                fontSize = 11.sp,
                                color = InkMuted
                            )
                        }
                        Row(verticalAlignment = Alignment.CenterVertically) {
                            if (todayPending.isNotEmpty()) {
                                Button(
                                    onClick = {
                                        // 已完成的也留在队列里（列表里标「已学习」），
                                        // 起播位置落在第一项没听的。
                                        val start = stats.todayTasks.indexOfFirst {
                                            !plan.isDone(it.courseId, it.unitId, it.stage)
                                        }.coerceAtLeast(0)
                                        PlayerApi.act { it.ensurePlanQueue(stats.todayTasks, start) }
                                        nav.openPlayer()
                                    },
                                    shape = RoundedCornerShape(999.dp)
                                ) {
                                    Icon(Icons.Default.PlayArrow, null, modifier = Modifier.size(16.dp))
                                    Spacer(Modifier.width(4.dp))
                                    Text("开始", fontSize = 12.sp)
                                }
                                Spacer(Modifier.width(6.dp))
                            }
                            TextButton(onClick = {
                                AppGraph.store.advancePlanDay(today)
                                val next = AppGraph.store.state.value.plan ?: return@TextButton
                                val tasks = PlanEngine.stats(next, today).todayTasks
                                if (tasks.isEmpty()) return@TextButton
                                val start = tasks.indexOfFirst {
                                    !next.isDone(it.courseId, it.unitId, it.stage)
                                }.coerceAtLeast(0)
                                PlayerApi.act { it.ensurePlanQueue(tasks, start) }
                                nav.openPlayer()
                            }) { Text("提前学", fontSize = 12.sp) }
                        }
                    }
                    if (stats.todayTasks.isNotEmpty() || skippedToday.isNotEmpty()) {
                        Spacer(Modifier.height(10.dp))
                        stats.todayTasks.forEach { t ->
                            PlanTaskRow(
                                task = t,
                                plan = plan,
                                today = today,
                                canSkip = true,
                                onPlay = {
                                    PlayerApi.act { it.playPlanTask(t) }
                                    nav.openPlayer()
                                },
                                onSkip = { AppGraph.store.skipPlanTask(t.courseId, t.unitId, t.stage) },
                                onUnskip = { AppGraph.store.unskipPlanTask(t.courseId, t.unitId, t.stage) },
                                onRemove = {
                                    AppGraph.store.removeUnitFromPlan(t.courseId, t.unitId, today)
                                    UiToast.show("已移出计划，可在「课程」里恢复")
                                }
                            )
                        }
                        skippedToday.forEach { t ->
                            PlanTaskRow(
                                task = t,
                                plan = plan,
                                today = today,
                                canSkip = false,
                                onPlay = {},
                                onSkip = {},
                                onUnskip = { AppGraph.store.unskipPlanTask(t.courseId, t.unitId, t.stage) },
                                onRemove = {
                                    AppGraph.store.removeUnitFromPlan(t.courseId, t.unitId, today)
                                    UiToast.show("已移出计划，可在「课程」里恢复")
                                }
                            )
                        }
                    }
                    if (backCount > 0 || stats.deferred.isNotEmpty()) {
                        Spacer(Modifier.height(8.dp))
                        Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                            if (backCount > 0) SmallPill("补 $backCount 项", active = true)
                            if (stats.deferred.isNotEmpty()) SmallPill("+${stats.deferred.size} 明天")
                        }
                    }
                }

                Spacer(Modifier.height(16.dp))

                // 课程：加 / 移出 / 恢复
                SoftCard(Modifier.padding(horizontal = 20.dp)) {
                    Row(verticalAlignment = Alignment.CenterVertically) {
                        Text("课程", fontSize = 15.sp, fontWeight = FontWeight.SemiBold, modifier = Modifier.weight(1f))
                        TextButton(onClick = { showAddCourse = true }) {
                            Icon(Icons.Default.Add, null, modifier = Modifier.size(16.dp), tint = Brand)
                            Spacer(Modifier.width(2.dp))
                            Text("加课程", fontSize = 12.sp)
                        }
                    }
                    courses.filterNot { it.removed }.forEach { c ->
                        Row(
                            Modifier.fillMaxWidth().padding(vertical = 7.dp),
                            verticalAlignment = Alignment.CenterVertically
                        ) {
                            Column(Modifier.weight(1f)) {
                                Text(c.title, fontSize = 13.sp, fontWeight = FontWeight.Medium, maxLines = 1)
                                Text("${c.units} 课 · 已学 ${c.doneUnits}", fontSize = 10.sp, color = InkMuted)
                            }
                            TextButton(onClick = { confirmRemove = c }) { Text("移出", fontSize = 12.sp) }
                        }
                    }
                    val removed = courses.filter { it.removed }
                    if (removed.isNotEmpty()) {
                        Spacer(Modifier.height(6.dp))
                        Text("已移出", fontSize = 11.sp, color = InkMuted)
                        removed.forEach { c ->
                            Row(
                                Modifier.fillMaxWidth().padding(vertical = 4.dp),
                                verticalAlignment = Alignment.CenterVertically
                            ) {
                                Text(
                                    c.title,
                                    fontSize = 13.sp,
                                    color = InkMuted,
                                    maxLines = 1,
                                    modifier = Modifier.weight(1f)
                                )
                                TextButton(onClick = { AppGraph.store.restoreCourseToPlan(c.id, today) }) {
                                    Text("恢复", fontSize = 12.sp)
                                }
                            }
                        }
                    }
                }

                Spacer(Modifier.height(16.dp))
                SectionLabel("接下来 7 天")

                LazyRow(
                    contentPadding = PaddingValues(horizontal = 20.dp),
                    horizontalArrangement = Arrangement.spacedBy(8.dp)
                ) {
                    items(calendar, key = { it.date.toString() }) { day ->
                        DayChip(
                            day = day,
                            selected = day.date == selectedDate,
                            isToday = day.date == today
                        ) { selectedDate = day.date }
                    }
                }

                Spacer(Modifier.height(10.dp))
                val dayTasks = calendar.firstOrNull { it.date == selectedDate }?.tasks.orEmpty()
                SoftCard(Modifier.padding(horizontal = 20.dp)) {
                    Text(
                        if (selectedDate == today) "今天 · ${dayTasks.size} 项" else "${selectedDate.format(MD)} · ${dayTasks.size} 项",
                        fontSize = 13.sp,
                        fontWeight = FontWeight.SemiBold
                    )
                    if (dayTasks.isEmpty()) {
                        Text("这天没有安排", fontSize = 11.sp, color = InkMuted, modifier = Modifier.padding(top = 4.dp))
                    } else {
                        Spacer(Modifier.height(6.dp))
                        dayTasks.forEach { t ->
                            PlanTaskRow(
                                task = t,
                                plan = plan,
                                today = today,
                                canSkip = t.date <= today,
                                onPlay = {
                                    PlayerApi.act { it.playPlanTask(t) }
                                    nav.openPlayer()
                                },
                                onSkip = { AppGraph.store.skipPlanTask(t.courseId, t.unitId, t.stage) },
                                onUnskip = { AppGraph.store.unskipPlanTask(t.courseId, t.unitId, t.stage) },
                                onRemove = {
                                    AppGraph.store.removeUnitFromPlan(t.courseId, t.unitId, today)
                                    UiToast.show("已移出计划，可在「课程」里恢复")
                                }
                            )
                        }
                    }
                }
            }

            if (confirmReset) {
                AlertDialog(
                    onDismissRequest = { confirmReset = false },
                    title = { Text("重新制定计划") },
                    text = { Text("已完成的复习记录会被清空，日程按新参数重排。") },
                    confirmButton = {
                        TextButton(onClick = {
                            AppGraph.store.clearPlan()
                            confirmReset = false
                        }) { Text("确认清空") }
                    },
                    dismissButton = {
                        TextButton(onClick = { confirmReset = false }) { Text("取消") }
                    }
                )
            }

            if (showAddCourse) {
                val candidates = entries.filter { e -> courses.none { it.id == e.id && !it.removed } }
                AlertDialog(
                    onDismissRequest = { showAddCourse = false },
                    title = { Text("加课程") },
                    text = {
                        Column(Modifier.verticalScroll(rememberScrollState())) {
                            Text(
                                "新课程从今天这一批开始学；已首学的课程日程不动，还没首学的顺延。",
                                fontSize = 11.sp,
                                color = InkMuted,
                                modifier = Modifier.padding(bottom = 8.dp)
                            )
                            if (candidates.isEmpty()) {
                                Text("已安装的课程都在计划里了", fontSize = 12.sp, color = InkMuted)
                            }
                            candidates.forEach { entry ->
                                Row(
                                    Modifier
                                        .fillMaxWidth()
                                        .clip(RoundedCornerShape(10.dp))
                                        .clickable {
                                            val unitIds = AppGraph.registry.get(entry.id)?.units?.map { it.id }
                                                .orEmpty()
                                            AppGraph.store.addCourseToPlan(entry.id, unitIds, today)
                                            showAddCourse = false
                                        }
                                        .padding(horizontal = 8.dp, vertical = 8.dp),
                                    verticalAlignment = Alignment.CenterVertically
                                ) {
                                    Column(Modifier.weight(1f)) {
                                        Text(entry.title, fontSize = 13.sp, fontWeight = FontWeight.Medium)
                                        Text("${entry.unitCount} 课", fontSize = 10.sp, color = InkMuted)
                                    }
                                    Icon(Icons.Default.Add, "加入", tint = Brand, modifier = Modifier.size(18.dp))
                                }
                            }
                        }
                    },
                    confirmButton = {
                        TextButton(onClick = { showAddCourse = false }) { Text("关闭") }
                    }
                )
            }

            confirmRemove?.let { c ->
                AlertDialog(
                    onDismissRequest = { confirmRemove = null },
                    title = { Text("移出「${c.title}」") },
                    text = { Text("移出后不再排进日程，已学记录保留，可以随时恢复。") },
                    confirmButton = {
                        TextButton(onClick = {
                            AppGraph.store.removeCourseFromPlan(c.id, today)
                            confirmRemove = null
                        }) { Text("移出") }
                    },
                    dismissButton = {
                        TextButton(onClick = { confirmRemove = null }) { Text("取消") }
                    }
                )
            }

            if (showAdjust) {
                AlertDialog(
                    onDismissRequest = { showAdjust = false },
                    title = { Text("调整计划节奏") },
                    text = {
                        Column(Modifier.verticalScroll(rememberScrollState())) {
                            StepperRow("每天新学", "$adjDailyNew 课", 1, 10, adjDailyNew) { v ->
                                adjDailyNew = v
                                if (adjMaxDaily < v) adjMaxDaily = v
                            }
                            Spacer(Modifier.height(8.dp))
                            StepperRow(
                                "每天最多",
                                "$adjMaxDaily 项",
                                adjDailyNew.coerceAtLeast(2),
                                30,
                                adjMaxDaily
                            ) { v -> adjMaxDaily = v.coerceAtLeast(adjDailyNew) }
                            Spacer(Modifier.height(12.dp))
                            Text("复习强度", fontSize = 13.sp, fontWeight = FontWeight.Medium)
                            Spacer(Modifier.height(6.dp))
                            PlanEngine.PRESETS.forEachIndexed { i, preset ->
                                Row(
                                    Modifier
                                        .fillMaxWidth()
                                        .clip(RoundedCornerShape(10.dp))
                                        .clickable { adjPreset = i }
                                        .background(
                                            if (adjPreset == i) Color(0xFFEDEEFC) else Color.Transparent
                                        )
                                        .padding(horizontal = 8.dp, vertical = 7.dp),
                                    verticalAlignment = Alignment.CenterVertically
                                ) {
                                    Column(Modifier.weight(1f)) {
                                        Text(preset.name, fontSize = 12.sp, fontWeight = FontWeight.Medium)
                                        Text(preset.desc, fontSize = 10.sp, color = InkMuted)
                                    }
                                    if (adjPreset == i) {
                                        Icon(
                                            Icons.Default.CheckCircle,
                                            null,
                                            tint = Brand,
                                            modifier = Modifier.size(16.dp)
                                        )
                                    }
                                }
                            }
                        }
                    },
                    confirmButton = {
                        TextButton(onClick = {
                            val preset = PlanEngine.PRESETS.getOrNull(adjPreset)
                                ?: PlanEngine.PRESETS.first()
                            AppGraph.store.savePlan(
                                plan.withParams(adjDailyNew, adjMaxDaily, preset.intervals)
                            )
                            showAdjust = false
                        }) { Text("保存") }
                    },
                    dismissButton = {
                        TextButton(onClick = { showAdjust = false }) { Text("取消") }
                    }
                )
            }
        }
    }
}

@Composable
private fun PlanBuilder(nav: NavState, store: StoreState) {
    val listRev by AppGraph.registry.listRevision.collectAsState()
    val courses = remember(listRev) { AppGraph.registry.all() }
    // 默认把已安装的课程都排进去，用户可以自己取消
    var selected by remember(courses) { mutableStateOf(courses.map { it.id }.toSet()) }
    var dailyNew by remember { mutableIntStateOf(3) }
    var presetIndex by remember { mutableIntStateOf(1) }
    var maxDaily by remember { mutableIntStateOf(12) }

    val snapshot = remember(selected, courses) {
        PlanEngine.interleave(
            courses.filter { it.id in selected }
                .mapNotNull { entry ->
                    AppGraph.registry.get(entry.id)?.let { pkg -> entry.id to pkg.units.map { it.id } }
                }
        )
    }
    val days = if (snapshot.isEmpty()) 0 else (snapshot.size + dailyNew - 1) / dailyNew
    val endDate = LocalDate.now().plusDays((days - 1).coerceAtLeast(0).toLong())

    Column(
        Modifier
            .fillMaxSize()
            .verticalScroll(rememberScrollState())
            .padding(bottom = 24.dp)
    ) {
        SoftCard(Modifier.padding(horizontal = 20.dp)) {
            Text("选课程", fontSize = 15.sp, fontWeight = FontWeight.SemiBold)
            Spacer(Modifier.height(10.dp))
            if (courses.isEmpty()) {
                Text("还没有课程，先去导入", fontSize = 12.sp, color = InkMuted)
            }
            courses.forEach { entry ->
                val checked = entry.id in selected
                Row(
                    Modifier
                        .fillMaxWidth()
                        .clickable {
                            selected = if (checked) selected - entry.id else selected + entry.id
                        }
                        .padding(vertical = 7.dp),
                    verticalAlignment = Alignment.CenterVertically
                ) {
                    Icon(
                        if (checked) Icons.Default.CheckCircle else Icons.Default.RadioButtonUnchecked,
                        null,
                        tint = if (checked) Brand else Color(0xFFC7CBD8),
                        modifier = Modifier.size(20.dp)
                    )
                    Spacer(Modifier.width(10.dp))
                    Column(Modifier.weight(1f)) {
                        Text(entry.title, fontSize = 13.sp, fontWeight = FontWeight.Medium)
                        Text(
                            "${entry.unitCount} 课" +
                                if (entry.subtitleUnits > 0) " · 逐句 ${entry.subtitleUnits}" else " · 仅整课",
                            fontSize = 10.sp,
                            color = InkMuted
                        )
                    }
                    Text(
                        "${store.completed.count { it.startsWith("${entry.id}|") }} 已学",
                        fontSize = 10.sp,
                        color = InkMuted
                    )
                }
            }
        }

        Spacer(Modifier.height(10.dp))
        SoftCard(Modifier.padding(horizontal = 20.dp)) {
            StepperRow("每天新学", "$dailyNew 课", 1, 10, dailyNew) { v ->
                dailyNew = v
                if (maxDaily < v) maxDaily = v
            }
            Spacer(Modifier.height(10.dp))
            StepperRow("每天最多", "$maxDaily 项", dailyNew.coerceAtLeast(2), 30, maxDaily) { v ->
                maxDaily = v.coerceAtLeast(dailyNew)
            }
        }

        Spacer(Modifier.height(10.dp))
        SoftCard(Modifier.padding(horizontal = 20.dp)) {
            Text("复习强度", fontSize = 15.sp, fontWeight = FontWeight.SemiBold)
            Spacer(Modifier.height(10.dp))
            PlanEngine.PRESETS.forEachIndexed { i, preset ->
                Row(
                    Modifier
                        .fillMaxWidth()
                        .clip(RoundedCornerShape(12.dp))
                        .clickable { presetIndex = i }
                        .background(if (presetIndex == i) Color(0xFFEDEEFC) else Color.Transparent)
                        .padding(horizontal = 10.dp, vertical = 8.dp),
                    verticalAlignment = Alignment.CenterVertically
                ) {
                    Column(Modifier.weight(1f)) {
                        Text(preset.name, fontSize = 13.sp, fontWeight = FontWeight.SemiBold)
                        Text(preset.desc, fontSize = 10.sp, color = InkMuted)
                    }
                    if (presetIndex == i) SmallPill("已选", active = true)
                }
            }
        }

        Spacer(Modifier.height(10.dp))
        SoftCard(Modifier.padding(horizontal = 20.dp)) {
            Text("计划预览", fontSize = 13.sp, fontWeight = FontWeight.SemiBold)
            Text(
                if (snapshot.isEmpty()) "先选至少一门课程"
                else "${snapshot.size} 课 · 首学 $days 天 · 约 ${endDate.format(MD)} 结束",
                fontSize = 11.sp,
                color = InkMuted,
                modifier = Modifier.padding(top = 3.dp)
            )
            Spacer(Modifier.height(12.dp))
            Button(
                onClick = {
                    AppGraph.store.savePlan(
                        Plan(
                            startDate = LocalDate.now().toString(),
                            dailyNew = dailyNew,
                            intervals = PlanEngine.PRESETS[presetIndex].intervals,
                            maxDaily = maxDaily,
                            units = snapshot,
                            createdAt = System.currentTimeMillis()
                        )
                    )
                },
                enabled = snapshot.isNotEmpty(),
                modifier = Modifier.fillMaxWidth()
            ) {
                Text(if (snapshot.isEmpty()) "选择课程后可生成" else "生成计划")
            }
        }
    }
}

/**
 * 一条计划任务。整行点 = 播；右侧圆圈 = 标记完成；左滑 = 跳过今天；长按 = 不再学这一课。
 * 跳过是「今天不学」，明天它作为补项回来，所以行还留在列表里，可以撤销。
 */
@OptIn(ExperimentalFoundationApi::class, ExperimentalMaterial3Api::class)
@Composable
private fun PlanTaskRow(
    task: PlanTask,
    plan: Plan,
    today: LocalDate,
    canSkip: Boolean,
    onPlay: () -> Unit,
    onSkip: () -> Unit,
    onUnskip: () -> Unit,
    onRemove: () -> Unit
) {
    val done = plan.isDone(task.courseId, task.unitId, task.stage)
    val skipped = plan.isSkippedOn(task.courseId, task.unitId, task.stage, today)
    var menuOpen by remember { mutableStateOf(false) }
    val skipNow by rememberUpdatedState(onSkip)
    val dismissState = rememberSwipeToDismissBoxState(
        confirmValueChange = { value ->
            // 返回 false：行不消失，弹回原位，只是标记成「已跳过」
            if (value == SwipeToDismissBoxValue.EndToStart) skipNow()
            false
        }
    )
    val (course, unit) = remember(task.courseId, task.unitId) {
        AppGraph.registry.describe(task.courseId, task.unitId)
    }

    Box {
        SwipeToDismissBox(
            state = dismissState,
            enableDismissFromStartToEnd = false,
            enableDismissFromEndToStart = canSkip && !skipped && !done,
            backgroundContent = {
                Box(
                    Modifier
                        .fillMaxSize()
                        .background(Color(0xFFFFF4E5))
                        .padding(end = 14.dp),
                    contentAlignment = Alignment.CenterEnd
                ) {
                    Text("跳过今天", fontSize = 12.sp, fontWeight = FontWeight.Medium, color = Color(0xFFC77800))
                }
            }
        ) {
            Row(
                Modifier
                    .fillMaxWidth()
                    .background(Color.White)
                    .combinedClickable(
                        onClick = onPlay,
                        onLongClick = { menuOpen = true }
                    )
                    .padding(vertical = 6.dp),
                verticalAlignment = Alignment.CenterVertically
            ) {
                Text(
                    if (skipped) "已跳过" else stageLabel(task.stage),
                    fontSize = 9.sp,
                    color = when {
                        skipped -> InkMuted
                        task.isNew -> Brand
                        else -> Color(0xFF8A6D3B)
                    },
                    modifier = Modifier
                        .clip(RoundedCornerShape(5.dp))
                        .background(
                            when {
                                skipped -> Color(0xFFF1F2F6)
                                task.isNew -> Color(0xFFEDEEFC)
                                else -> Color(0xFFFBF3E2)
                            }
                        )
                        .padding(horizontal = 5.dp, vertical = 2.dp)
                )
                Spacer(Modifier.width(8.dp))
                Column(Modifier.weight(1f)) {
                    Text(
                        unit,
                        fontSize = 13.sp,
                        fontWeight = FontWeight.Medium,
                        color = if (done || skipped) InkMuted else InkPrimary,
                        textDecoration = if (skipped) TextDecoration.LineThrough else null,
                        maxLines = 1
                    )
                    Text(
                        if (task.date.isBefore(today)) "$course · 补 ${task.date.format(MD)}" else course,
                        fontSize = 10.sp,
                        color = InkMuted,
                        maxLines = 1
                    )
                }
                if (skipped) {
                    TextButton(onClick = onUnskip) { Text("撤销", fontSize = 12.sp) }
                } else {
                    IconButton(onClick = {
                        if (done) AppGraph.store.undoPlanTask(task.courseId, task.unitId, task.stage)
                        else AppGraph.store.completePlanTask(task.courseId, task.unitId, task.stage)
                    }) {
                        Icon(
                            if (done) Icons.Default.CheckCircle else Icons.Default.RadioButtonUnchecked,
                            if (done) "撤销完成" else "标记完成",
                            tint = if (done) Brand else Color(0xFFC7CBD8),
                            modifier = Modifier.size(20.dp)
                        )
                    }
                }
            }
        }
        DropdownMenu(expanded = menuOpen, onDismissRequest = { menuOpen = false }) {
            DropdownMenuItem(
                text = { Text("不再学这一课") },
                onClick = {
                    menuOpen = false
                    onRemove()
                }
            )
        }
    }
}

@Composable
private fun DayChip(day: PlanDay, selected: Boolean, isToday: Boolean, onClick: () -> Unit) {
    val pending = day.tasks.size
    Column(
        Modifier
            .width(62.dp)
            .clip(RoundedCornerShape(14.dp))
            .background(if (selected) Brand else Color.White)
            .clickable(onClick = onClick)
            .padding(vertical = 10.dp, horizontal = 6.dp),
        horizontalAlignment = Alignment.CenterHorizontally
    ) {
        Text(
            if (isToday) "今天" else "周${WEEK_CN[day.date.dayOfWeek.value - 1]}",
            fontSize = 10.sp,
            color = if (selected) Color.White.copy(alpha = 0.85f) else InkMuted
        )
        Spacer(Modifier.height(3.dp))
        Text(
            "${day.date.dayOfMonth}",
            fontSize = 15.sp,
            fontWeight = FontWeight.Bold,
            color = if (selected) Color.White else InkPrimary
        )
        Spacer(Modifier.height(3.dp))
        Text(
            if (pending == 0) "—" else "$pending 项",
            fontSize = 9.sp,
            color = if (selected) Color.White.copy(alpha = 0.85f) else InkMuted
        )
    }
}

@Composable
private fun StepperRow(label: String, value: String, min: Int, max: Int, current: Int, onChange: (Int) -> Unit) {
    Row(verticalAlignment = Alignment.CenterVertically) {
        Column(Modifier.weight(1f)) {
            Text(label, fontSize = 13.sp, fontWeight = FontWeight.Medium)
            Text(value, fontSize = 11.sp, color = InkMuted)
        }
        IconButton(onClick = { if (current > min) onChange(current - 1) }) {
            Icon(Icons.Default.Remove, "减少", tint = InkMuted, modifier = Modifier.size(18.dp))
        }
        Text("$current", fontSize = 15.sp, fontWeight = FontWeight.Bold, color = InkPrimary)
        IconButton(onClick = { if (current < max) onChange(current + 1) }) {
            Icon(Icons.Default.Add, "增加", tint = Brand, modifier = Modifier.size(18.dp))
        }
    }
}

@Composable
private fun MiniStat(label: String, value: String) {
    Column {
        Text(value, fontSize = 14.sp, fontWeight = FontWeight.Bold, color = InkPrimary)
        Text(label, fontSize = 10.sp, color = InkMuted)
    }
}
