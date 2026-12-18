package com.lingua.app.ui.screens

import androidx.compose.foundation.background
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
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
import androidx.compose.material.icons.filled.ChevronRight
import androidx.compose.material.icons.filled.PlayArrow
import androidx.compose.material.icons.filled.Settings
import androidx.compose.material3.Button
import androidx.compose.material3.ButtonDefaults
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.LinearProgressIndicator
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.collectAsState
import androidx.compose.runtime.getValue
import androidx.compose.runtime.remember
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.Brush
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import com.lingua.app.data.course.CourseEntry
import com.lingua.app.data.course.CourseHolder
import com.lingua.app.data.plan.PlanEngine
import com.lingua.app.data.plan.PlanStats
import com.lingua.app.data.plan.PlanTask
import com.lingua.app.data.store.AppGraph
import com.lingua.app.data.store.Plan
import com.lingua.app.data.store.StoreState
import com.lingua.app.data.store.mergedDaily
import com.lingua.app.player.PlayState
import com.lingua.app.player.PlayerApi
import com.lingua.app.ui.ImportIntent
import com.lingua.app.ui.NavState
import com.lingua.app.ui.Screen
import com.lingua.app.ui.SectionLabel
import com.lingua.app.ui.SmallPill
import com.lingua.app.ui.SoftCard
import com.lingua.app.ui.theme.Brand
import com.lingua.app.ui.theme.InkMuted
import com.lingua.app.ui.theme.InkPrimary
import java.time.LocalDate
import java.time.LocalTime

private val WEEK = listOf("周一", "周二", "周三", "周四", "周五", "周六", "周日")

@Composable
fun HomeScreen(nav: NavState, store: StoreState, play: PlayState) {
    val today = LocalDate.now()
    val seconds = store.mergedDaily()[today.toString()] ?: 0L
    val goalSeconds = store.settings.goalMinutes * 60L
    val fraction = if (goalSeconds <= 0) 0f else (seconds.toFloat() / goalSeconds).coerceIn(0f, 1f)
    val minutes = seconds / 60
    val streak = remember(store.daily, store.remoteDaily) { AppGraph.store.streakDays() }

    val plan = store.plan
    LaunchedEffect(plan, today) { AppGraph.store.ensureTodayPlan(today) }
    val stats = remember(plan, today) { plan?.let { PlanEngine.stats(it, today) } }
    val listRev by AppGraph.registry.listRevision.collectAsState()
    val courses = remember(listRev) { AppGraph.registry.all() }

    Column(
        Modifier
            .fillMaxSize()
            .verticalScroll(rememberScrollState())
            .padding(bottom = 24.dp)
    ) {
        // ---------- 问候 ----------
        Row(
            Modifier.fillMaxWidth().padding(start = 20.dp, end = 8.dp, top = 18.dp, bottom = 12.dp),
            verticalAlignment = Alignment.CenterVertically
        ) {
            Column(Modifier.weight(1f)) {
                Text(
                    "${greeting()}，继续听一会儿",
                    fontSize = 22.sp,
                    fontWeight = FontWeight.Bold,
                    color = InkPrimary
                )
                Text(
                    "${today.monthValue} 月 ${today.dayOfMonth} 日 · ${WEEK[today.dayOfWeek.value - 1]}",
                    fontSize = 12.sp,
                    color = InkMuted,
                    modifier = Modifier.padding(top = 3.dp)
                )
            }
            IconButton(onClick = { nav.go(Screen.Settings) }) {
                Icon(Icons.Default.Settings, "设置", tint = InkMuted)
            }
        }

        // ---------- 今日目标（紧凑） ----------
        SoftCard(Modifier.padding(horizontal = 20.dp)) {
            Row(verticalAlignment = Alignment.CenterVertically) {
                Box(contentAlignment = Alignment.Center) {
                    CircularProgressIndicator(
                        progress = { fraction },
                        modifier = Modifier.size(62.dp),
                        color = Brand,
                        strokeWidth = 6.dp,
                        trackColor = Color(0xFFECEEF5)
                    )
                    Column(horizontalAlignment = Alignment.CenterHorizontally) {
                        Text("$minutes", fontSize = 18.sp, fontWeight = FontWeight.Bold, color = InkPrimary)
                        Text("/${store.settings.goalMinutes}分", fontSize = 9.sp, color = InkMuted)
                    }
                }
                Spacer(Modifier.width(16.dp))
                Column(Modifier.weight(1f)) {
                    Text(
                        if (seconds >= goalSeconds) "今日目标已达成" else if (seconds > 0) "再听 ${(goalSeconds - seconds + 59) / 60} 分钟达标" else "今天还没开始",
                        fontSize = 14.sp,
                        fontWeight = FontWeight.SemiBold,
                        color = InkPrimary
                    )
                    Spacer(Modifier.height(6.dp))
                    Row(horizontalArrangement = Arrangement.spacedBy(6.dp)) {
                        SmallPill("连续 $streak 天", active = streak > 0)
                        SmallPill("已学 ${store.completed.size} 课")
                    }
                }
            }
        }

        Spacer(Modifier.height(14.dp))

        // ---------- 学习计划 ----------
        if (plan != null && stats != null) {
            PlanTodayCard(nav, plan, stats, store, play, courses)
        } else {
            SoftCard(Modifier.padding(horizontal = 20.dp), onClick = { nav.go(Screen.Plan) }) {
                Row(verticalAlignment = Alignment.CenterVertically) {
                    Column(Modifier.weight(1f)) {
                        Text("制定学习计划", fontSize = 16.sp, fontWeight = FontWeight.SemiBold, color = InkPrimary)
                    }
                    Icon(Icons.Default.ChevronRight, null, tint = InkMuted)
                }
            }
        }

        Spacer(Modifier.height(14.dp))

        // ---------- 继续学习 ----------
        ContinueCard(nav, store, play)

        Spacer(Modifier.height(18.dp))
        SectionLabel("我的课程", "${courses.size} 门")
        CourseCarousel(nav, store, courses)
        Spacer(Modifier.height(16.dp))
    }
}

private fun greeting(): String = when (LocalTime.now().hour) {
    in 5..10 -> "早上好"
    in 11..13 -> "中午好"
    in 14..17 -> "下午好"
    in 18..22 -> "晚上好"
    else -> "夜深了"
}

/** 点击「今日计划」整卡时该做什么；播完、没安排、课程失效都不该把人赶去计划页。 */
internal sealed interface TodayStartIntent {
    data class PlanQueue(val tasks: List<PlanTask>, val startIndex: Int) : TodayStartIntent
    data object FreePlay : TodayStartIntent
    data object ImportCourse : TodayStartIntent
}

internal fun resolveTodayStartIntent(
    tasks: List<PlanTask>,
    plan: Plan,
    availableCourseIds: Set<String>,
    lastCourseId: String?,
    lastUnitId: String?
): TodayStartIntent {
    val playable = tasks.filter { it.courseId in availableCourseIds }
    if (playable.isEmpty()) {
        return if (availableCourseIds.isEmpty()) {
            TodayStartIntent.ImportCourse
        } else {
            TodayStartIntent.FreePlay
        }
    }
    // 学完了也进今日清单：先找第一个没学完的；全学完就回到上次听到的那一课续播
    val pending = playable.indexOfFirst { !plan.isDone(it.courseId, it.unitId, it.stage) }
    val resume = playable.indexOfFirst { it.courseId == lastCourseId && it.unitId == lastUnitId }
    val start = when {
        pending >= 0 -> pending
        resume >= 0 -> resume
        else -> 0
    }
    return TodayStartIntent.PlanQueue(playable, start)
}

private fun startFreePlay(nav: NavState, store: StoreState, play: PlayState) {
    // 队列播完时 unitId 还留着最后一条，但播放器已停在边界；此时 resume 会立刻结束，
    // 必须按「继续学习」的锚点重新起播。
    if (play.unitId.isNotBlank() && play.boundary != "last") {
        PlayerApi.act {
            it.resume()
            nav.openPlayer()
        }
        return
    }
    val cid = store.lastCourseId ?: store.settings.activeCourseId
    val pkg = AppGraph.registry.get(cid) ?: CourseHolder.course
    val unitId = store.lastUnitId ?: pkg.units.firstOrNull()?.id
    val unit = unitId?.let { id -> pkg.units.firstOrNull { it.id == id } }
    if (unit == null) {
        nav.goImport(ImportIntent.Add)
        return
    }
    PlayerApi.act {
        it.playFrom(pkg.id, unit.id, store.lastSeg)
        nav.openPlayer()
    }
}

@Composable
private fun PlanTodayCard(
    nav: NavState,
    plan: Plan,
    stats: PlanStats,
    store: StoreState,
    play: PlayState,
    courses: List<CourseEntry>
) {
    val today = LocalDate.now()
    val tasks = stats.todayTasks
    val pending = tasks.filterNot { plan.isDone(it.courseId, it.unitId, it.stage) }
    val doneCount = tasks.size - pending.size
    val deferredCount = tasks.count { it.date.isBefore(today) }
    val availableCourseIds = courses.map { it.id }.toSet()
    val invalidCount = tasks.count { it.courseId !in availableCourseIds }
    val playable = tasks.filter { it.courseId in availableCourseIds }
    val pendingIndex = playable.indexOfFirst { !plan.isDone(it.courseId, it.unitId, it.stage) }
    val resumeIndex = playable.indexOfFirst {
        it.courseId == store.lastCourseId && it.unitId == store.lastUnitId
    }
    val startIndex = when {
        pendingIndex >= 0 -> pendingIndex
        resumeIndex >= 0 -> resumeIndex
        else -> 0
    }
    val startTask = playable.getOrNull(startIndex)
    val startSeg = if (startTask != null &&
        store.lastCourseId == startTask.courseId && store.lastUnitId == startTask.unitId
    ) store.lastSeg + 1 else 1

    val startToday: () -> Unit = {
        when (
            val intent = resolveTodayStartIntent(
                tasks, plan, availableCourseIds, store.lastCourseId, store.lastUnitId
            )
        ) {
            is TodayStartIntent.PlanQueue -> {
                // 队列要等服务起来才发得出去：进播放页也放进同一条命令，
                // 否则冷启动时播放页先开，播放列表会拿整本教材兜底
                PlayerApi.act {
                    it.ensurePlanQueue(intent.tasks, intent.startIndex)
                    nav.openPlayer()
                }
            }
            TodayStartIntent.FreePlay -> startFreePlay(nav, store, play)
            TodayStartIntent.ImportCourse -> nav.goImport(ImportIntent.Add)
        }
    }

    Column(
        Modifier
            .padding(horizontal = 20.dp)
            .clip(RoundedCornerShape(20.dp))
            .background(Brush.linearGradient(listOf(Color(0xFF6365DA), Color(0xFF9B7AE4))))
            .clickable { startToday() }
            .padding(18.dp)
    ) {
        Row(verticalAlignment = Alignment.CenterVertically) {
            Text("今日计划", fontSize = 12.sp, color = Color.White.copy(alpha = 0.85f))
            Spacer(Modifier.weight(1f))
            Text(
                if (tasks.isEmpty()) "今天休息" else "$doneCount / ${tasks.size} 已完成",
                fontSize = 11.sp,
                color = Color.White.copy(alpha = 0.9f)
            )
        }
        Spacer(Modifier.height(8.dp))
        Text(
            when {
                tasks.isEmpty() -> "今天休息"
                pending.isEmpty() -> "今天的任务都听完了"
                else -> "${pending.size} 项待听 · 约 ${pending.sumOf { taskMinutes(it) }} 分钟"
            },
            fontSize = 20.sp,
            fontWeight = FontWeight.Bold,
            color = Color.White
        )
        Spacer(Modifier.height(6.dp))
        if (startTask != null) {
            Text(
                "从「${taskText(startTask)}」第 $startSeg 句继续",
                fontSize = 11.sp,
                color = Color.White.copy(alpha = 0.86f)
            )
        }
        if (deferredCount > 0) {
            Text(
                "补 $deferredCount 项",
                fontSize = 11.sp,
                color = Color(0xFFFFE0A3)
            )
        }
        if (invalidCount > 0) {
            Text(
                "$invalidCount 项失效",
                fontSize = 11.sp,
                color = Color(0xFFFFC7C2)
            )
        }

        if (tasks.isNotEmpty()) {
            Spacer(Modifier.height(10.dp))
            LinearProgressIndicator(
                progress = { if (tasks.isEmpty()) 0f else doneCount.toFloat() / tasks.size },
                color = Color.White,
                trackColor = Color.White.copy(alpha = 0.25f),
                modifier = Modifier.fillMaxWidth().height(4.dp)
            )
            Spacer(Modifier.height(12.dp))
            pending.take(3).forEach { t ->
                Row(
                    Modifier.fillMaxWidth().padding(vertical = 3.dp),
                    verticalAlignment = Alignment.CenterVertically
                ) {
                    Text(
                        stageLabel(t.stage),
                        fontSize = 10.sp,
                        color = Color.White,
                        modifier = Modifier
                            .clip(RoundedCornerShape(6.dp))
                            .background(Color.White.copy(alpha = 0.18f))
                            .padding(horizontal = 6.dp, vertical = 2.dp)
                    )
                    Spacer(Modifier.width(8.dp))
                    Text(
                        taskText(t),
                        fontSize = 12.sp,
                        color = Color.White.copy(alpha = 0.92f),
                        maxLines = 1,
                        modifier = Modifier.weight(1f)
                    )
                }
            }
            if (pending.size > 3) {
                Text(
                    "还有 ${pending.size - 3} 项",
                    fontSize = 11.sp,
                    color = Color.White.copy(alpha = 0.75f),
                    modifier = Modifier.padding(top = 2.dp)
                )
            }
        }

        Spacer(Modifier.height(12.dp))
        Row(Modifier.fillMaxWidth(), verticalAlignment = Alignment.CenterVertically) {
            Text(
                "计划开始于 ${plan.startDate} · 共 ${stats.totalUnits} 课",
                fontSize = 10.sp,
                color = Color.White.copy(alpha = 0.7f),
                modifier = Modifier.weight(1f)
            )
            Row(
                Modifier
                    .clip(RoundedCornerShape(999.dp))
                    .background(Color.White.copy(alpha = 0.18f))
                    .clickable { nav.go(Screen.Plan) }
                    .padding(horizontal = 10.dp, vertical = 5.dp),
                verticalAlignment = Alignment.CenterVertically
            ) {
                Text("计划详情", fontSize = 10.sp, color = Color.White)
                Icon(
                    Icons.Default.ChevronRight,
                    null,
                    tint = Color.White,
                    modifier = Modifier.size(13.dp)
                )
            }
        }
    }
}

@Composable
private fun ContinueCard(nav: NavState, store: StoreState, play: PlayState) {
    val playing = play.unitId.isNotBlank()
    val cid = if (playing) CourseHolder.course.id
    else store.lastCourseId ?: store.settings.activeCourseId
    val pkg = if (playing) CourseHolder.course
    else AppGraph.registry.get(cid) ?: CourseHolder.course
    val unitId = if (playing) play.unitId else store.lastUnitId ?: pkg.units.firstOrNull()?.id
    val unit = unitId?.let { id -> pkg?.units?.firstOrNull { it.id == id } }
    val seg = if (playing) play.currentSeg else store.lastSeg

    if (unit == null) {
        // 空态直接给出下一步，别让新用户卡在「还没有课程」上
        SoftCard(
            Modifier.padding(horizontal = 20.dp),
            onClick = { nav.goImport(ImportIntent.Add) }
        ) {
            Row(verticalAlignment = Alignment.CenterVertically) {
                Column(Modifier.weight(1f)) {
                    Text("还没有课程", fontWeight = FontWeight.SemiBold)
                    Text("导入一个课程包就能开始听", fontSize = 12.sp, color = InkMuted)
                }
                Icon(Icons.Default.ChevronRight, null, tint = InkMuted)
            }
        }
        return
    }

    SoftCard(
        Modifier.padding(horizontal = 20.dp),
        onClick = {
            PlayerApi.act {
                if (playing) it.resume() else it.playFrom(pkg.id, unit.id, seg)
                nav.openPlayer()
            }
        }
    ) {
        Row(verticalAlignment = Alignment.CenterVertically) {
            Column(Modifier.weight(1f)) {
                Text("继续学习", fontSize = 11.sp, color = Brand)
                Spacer(Modifier.height(4.dp))
                Text(unit.title, fontSize = 17.sp, fontWeight = FontWeight.Bold, color = InkPrimary, maxLines = 1)
                Text(
                    "${pkg.title} · ${unit.lessonLabel} · " +
                        if (unit.audio.any { it.lrc.isNotBlank() }) "第 ${seg + 1} 句" else "整课",
                    fontSize = 11.sp,
                    color = InkMuted,
                    maxLines = 1,
                    modifier = Modifier.padding(top = 3.dp)
                )
            }
            Spacer(Modifier.width(10.dp))
            Box(
                Modifier
                    .size(44.dp)
                    .clip(RoundedCornerShape(999.dp))
                    .background(Brand),
                contentAlignment = Alignment.Center
            ) {
                Icon(Icons.Default.PlayArrow, "播放", tint = Color.White, modifier = Modifier.size(24.dp))
            }
        }
    }
}

@Composable
private fun CourseCarousel(nav: NavState, store: StoreState, courses: List<CourseEntry>) {
    LazyRow(
        contentPadding = androidx.compose.foundation.layout.PaddingValues(horizontal = 20.dp),
        horizontalArrangement = Arrangement.spacedBy(10.dp),
        modifier = Modifier.fillMaxWidth()
    ) {
        items(courses, key = { it.id }) { entry ->
            val done = store.completed.count { it.startsWith("${entry.id}|") }
            Column(
                Modifier
                    .width(168.dp)
                    .clip(RoundedCornerShape(18.dp))
                    .background(Color.White)
                    .clickable {
                        // 只是决定翻开哪本书，不影响正在播放的内容
                        AppGraph.store.setActiveCourse(entry.id)
                        nav.goPlaylistDetail("course-${entry.id}")
                    }
                    .padding(14.dp)
            ) {
                Text(
                    entry.title,
                    fontSize = 14.sp,
                    fontWeight = FontWeight.SemiBold,
                    color = InkPrimary,
                    maxLines = 1
                )
                Spacer(Modifier.height(6.dp))
                Text(
                    "${entry.unitCount} 课 · 已学 $done" +
                        if (entry.builtIn) " · 内置" else "",
                    fontSize = 10.sp,
                    color = InkMuted
                )
                Spacer(Modifier.height(8.dp))
                LinearProgressIndicator(
                    progress = {
                        if (entry.unitCount == 0) 0f else (done.toFloat() / entry.unitCount).coerceIn(0f, 1f)
                    },
                    color = Color(0xFFB0B6EF),
                    trackColor = Color(0xFFECEEF5),
                    modifier = Modifier.fillMaxWidth().height(3.dp)
                )
            }
        }
        item {
            Column(
                Modifier
                    .width(120.dp)
                    .clip(RoundedCornerShape(18.dp))
                    .background(Color.White)
                    .clickable { nav.goImport(ImportIntent.Add) }
                    .padding(14.dp),
                horizontalAlignment = Alignment.CenterHorizontally,
                verticalArrangement = Arrangement.Center
            ) {
                Icon(Icons.Default.Add, "导入课程", tint = Brand)
                Spacer(Modifier.height(6.dp))
                Text("导入课程", fontSize = 12.sp, color = InkMuted)
            }
        }
    }
}

/** 计划任务的可读文案：「课程 · 课名」。 */
fun taskText(task: PlanTask): String {
    val (course, unit) = AppGraph.registry.describe(task.courseId, task.unitId)
    return "$course · $unit"
}

/** 估算时长用课程包里的真实时长；拿不到时退回 3 分钟。 */
private fun taskMinutes(task: PlanTask): Int {
    val unit = AppGraph.registry.get(task.courseId)?.units?.firstOrNull { it.id == task.unitId }
    val seconds = unit?.duration ?: 0.0
    return if (seconds > 0) (seconds / 60).toInt().coerceAtLeast(1) else 3
}

fun stageLabel(stage: Int): String = if (stage == 0) "首学" else "复习 $stage"
