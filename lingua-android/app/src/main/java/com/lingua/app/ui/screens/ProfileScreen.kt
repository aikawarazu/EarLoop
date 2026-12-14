package com.lingua.app.ui.screens

import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.clickable
import androidx.compose.foundation.horizontalScroll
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
import androidx.compose.foundation.layout.wrapContentWidth
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.LazyRow
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.verticalScroll
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.filled.ChevronRight
import androidx.compose.material.icons.filled.Delete
import androidx.compose.material.icons.filled.Download
import androidx.compose.material.icons.filled.Settings
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.LinearProgressIndicator
import androidx.compose.material3.Slider
import androidx.compose.material3.Switch
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.collectAsState
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableIntStateOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import com.lingua.app.data.course.CourseHolder
import com.lingua.app.data.net.AppUpdateInfo
import com.lingua.app.data.net.AppUpdater
import com.lingua.app.data.net.LanNet
import com.lingua.app.data.net.ProgressSync
import com.lingua.app.data.net.RemoteLog
import com.lingua.app.data.store.AppGraph
import com.lingua.app.data.store.Plan
import com.lingua.app.data.store.Settings
import com.lingua.app.data.store.StoreState
import com.lingua.app.data.store.mergedDaily
import com.lingua.app.player.PlaybackBus
import com.lingua.app.player.PlayerApi
import com.lingua.app.ui.NavState
import com.lingua.app.ui.PageHeader
import com.lingua.app.ui.Screen
import com.lingua.app.ui.SectionLabel
import com.lingua.app.ui.SoftCard
import com.lingua.app.ui.UiToast
import com.lingua.app.ui.components.AppUpdateDialog
import com.lingua.app.ui.theme.InkMuted
import com.lingua.app.ui.theme.heatColor
import com.lingua.app.ui.theme.InkPrimary
import java.time.LocalDate
import kotlinx.coroutines.launch

// ---------------- 我的 · GitHub 式贡献格 ----------------

@Composable
fun ProfileScreen(nav: NavState, store: StoreState) {
    val weeks = 26
    val grid = AppGraph.store.contributionGrid(weeks)
    val goalSeconds = store.settings.goalMinutes * 60L
    val goal = goalSeconds.coerceAtLeast(600L)
    val today = LocalDate.now()
    var selected by remember { mutableStateOf(today) }
    val picked = grid.firstOrNull { it.first == selected } ?: (today to 0L)
    val pickedSeconds = picked.second
    val detail = buildString {
        append("${picked.first.monthValue}月${picked.first.dayOfMonth}日")
        when {
            pickedSeconds <= 0L -> append(" · 没学")
            pickedSeconds < 60L -> append(" · 不到 1 分钟")
            else -> append(" · ${pickedSeconds / 60} 分钟")
        }
        if (pickedSeconds >= goal) append(" · 达标")
    }
    val gridScroll = rememberScrollState()
    LaunchedEffect(gridScroll.maxValue) { gridScroll.scrollTo(gridScroll.maxValue) }
    val streak = AppGraph.store.streakDays()
    val totalSeconds = store.mergedDaily().values.sum()
    val activeDays = store.mergedDaily().count { it.value > 0 }
    val ctx = LocalContext.current
    val scope = rememberCoroutineScope()
    var updateInfo by remember { mutableStateOf<AppUpdateInfo?>(null) }
    val host = store.settings.lanHost
    val port = store.settings.lanPort

    val cellSize = 18.dp
    val cellGap = 4.dp
    val monthRowHeight = 16.dp
    val cellShape = RoundedCornerShape(5.dp)

    Column(
        Modifier
            .fillMaxSize()
            .verticalScroll(rememberScrollState())
            .padding(bottom = 24.dp)
    ) {
        PageHeader(
            title = "我的",
            actions = {
                IconButton(onClick = { nav.go(Screen.Settings) }) {
                    Icon(Icons.Default.Settings, "设置", tint = InkMuted)
                }
            }
        )

        SoftCard(Modifier.padding(horizontal = 20.dp)) {
            Text("学习记录", fontSize = 16.sp, fontWeight = FontWeight.SemiBold)
            Spacer(Modifier.height(12.dp))

            Row {
                // 左：星期，只标 一 / 三 / 五 / 日
                Column(
                    verticalArrangement = Arrangement.spacedBy(cellGap),
                    modifier = Modifier.padding(end = 6.dp)
                ) {
                    Spacer(Modifier.height(monthRowHeight + cellGap))
                    for (day in 0 until 7) {
                        Box(Modifier.height(cellSize), contentAlignment = Alignment.CenterStart) {
                            val label = when (day) {
                                0 -> "一"
                                2 -> "三"
                                4 -> "五"
                                6 -> "日"
                                else -> ""
                            }
                            if (label.isNotEmpty()) Text(label, fontSize = 10.sp, color = InkMuted)
                        }
                    }
                }

                // 右：月份 + 格子，横向可滚，默认停在最右（今天）
                Column(
                    Modifier
                        .weight(1f)
                        .horizontalScroll(gridScroll)
                        .padding(end = 12.dp)
                ) {
                    Row(
                        Modifier.height(monthRowHeight),
                        horizontalArrangement = Arrangement.spacedBy(cellGap)
                    ) {
                        for (week in 0 until weeks) {
                            val monday = grid.getOrNull(week * 7)?.first
                            val prevMonday = grid.getOrNull((week - 1) * 7)?.first
                            val label = if (monday != null && (prevMonday == null || prevMonday.month != monday.month)) {
                                "${monday.monthValue}月"
                            } else {
                                null
                            }
                            Box(
                                Modifier
                                    .width(cellSize)
                                    .height(monthRowHeight),
                                contentAlignment = Alignment.BottomStart
                            ) {
                                if (label != null) {
                                    Text(
                                        label,
                                        fontSize = 10.sp,
                                        color = InkMuted,
                                        maxLines = 1,
                                        softWrap = false,
                                        modifier = Modifier.wrapContentWidth(Alignment.Start, unbounded = true)
                                    )
                                }
                            }
                        }
                    }
                    Spacer(Modifier.height(cellGap))
                    Row(horizontalArrangement = Arrangement.spacedBy(cellGap)) {
                        for (week in 0 until weeks) {
                            Column(verticalArrangement = Arrangement.spacedBy(cellGap)) {
                                for (day in 0 until 7) {
                                    val cell = grid.getOrNull(week * 7 + day)
                                    val date = cell?.first
                                    val seconds = cell?.second ?: 0L
                                    if (date == null || date.isAfter(today)) {
                                        // 未来的日期不画色块，也点不动
                                        Box(Modifier.size(cellSize))
                                    } else {
                                        Box(
                                            Modifier
                                                .size(cellSize)
                                                .clip(cellShape)
                                                .background(heatColor(seconds, goalSeconds))
                                                .then(
                                                    if (date == today) Modifier.border(2.dp, InkPrimary, cellShape)
                                                    else Modifier
                                                )
                                                .clickable { selected = date }
                                        )
                                    }
                                }
                            }
                        }
                    }
                }
            }

            Spacer(Modifier.height(10.dp))
            Text(detail, fontSize = 11.sp, color = InkMuted)
        }

        Spacer(Modifier.height(14.dp))
        SoftCard(Modifier.padding(horizontal = 20.dp)) {
            Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.SpaceBetween) {
                Stat("连续天数", "$streak 天")
                Stat("累计天数", "$activeDays 天")
                Stat("总时长", "${totalSeconds / 3600} 时 ${(totalSeconds % 3600) / 60} 分")
            }
            Spacer(Modifier.height(14.dp))
            Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.SpaceBetween) {
                Stat("已完成", "${store.completed.size} 课")
                Stat("收藏", "${store.favorites.size} 条")
                Stat("离线", "${AppGraph.cache.cachedCount()} 课")
            }
        }

        Spacer(Modifier.height(8.dp))
        val syncAt = ProgressSync.lastSyncAt(LocalContext.current)
        Text(
            "上次同步：" + if (syncAt == 0L) "从未" else fmtSyncTime(syncAt),
            fontSize = 11.sp,
            color = InkMuted,
            modifier = Modifier.padding(horizontal = 20.dp)
        )

        Spacer(Modifier.height(16.dp))
        SectionLabel("更多")
        SoftCard(
            Modifier.padding(horizontal = 20.dp, vertical = 5.dp),
            onClick = {
                if (host.isBlank()) {
                    UiToast.show("请先在播单页右上角的齿轮里设置资源站地址")
                } else {
                    scope.launch {
                        AppUpdater.check(ctx, host, port).fold(
                            onSuccess = { info ->
                                if (info == null) {
                                    UiToast.show("已是最新版本 ${AppUpdater.currentVersionName(ctx)}")
                                } else {
                                    updateInfo = info
                                }
                            },
                            onFailure = {
                                UiToast.show("检查失败：${it.message ?: "检查资源站地址"}")
                            }
                        )
                    }
                }
            }
        ) {
            Row(verticalAlignment = Alignment.CenterVertically) {
                Text(
                    "App 更新",
                    fontSize = 15.sp,
                    fontWeight = FontWeight.SemiBold,
                    modifier = Modifier.weight(1f)
                )
                Icon(Icons.Default.ChevronRight, null, tint = InkMuted)
            }
        }
        listOf(
            "意见反馈" to Screen.Feedback,
            "存储空间" to Screen.Storage,
            "设置" to Screen.Settings,
            "缓存管理" to Screen.Cache,
            "关于内容" to Screen.About
        ).forEach { (title, target) ->
            SoftCard(
                Modifier.padding(horizontal = 20.dp, vertical = 5.dp),
                onClick = { nav.go(target) }
            ) {
                Row(verticalAlignment = Alignment.CenterVertically) {
                    Text(
                        title,
                        fontSize = 15.sp,
                        fontWeight = FontWeight.SemiBold,
                        modifier = Modifier.weight(1f)
                    )
                    Icon(Icons.Default.ChevronRight, null, tint = InkMuted)
                }
            }
        }
    }
    updateInfo?.let {
        AppUpdateDialog(it, host, port, onDismiss = { updateInfo = null })
    }
}

@Composable
private fun Stat(label: String, value: String) {
    Column {
        Text(value, fontSize = 17.sp, fontWeight = FontWeight.Bold, color = InkPrimary)
        Text(label, fontSize = 11.sp, color = InkMuted, modifier = Modifier.padding(top = 2.dp))
    }
}

// ---------------- 设置 ----------------
