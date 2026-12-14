package com.lingua.app.ui.screens

import androidx.compose.foundation.background
import androidx.compose.foundation.clickable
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
import com.lingua.app.data.store.AppGraph
import com.lingua.app.player.PlaybackBus
import com.lingua.app.player.PlayerApi
import com.lingua.app.ui.NavState
import com.lingua.app.ui.PageHeader
import com.lingua.app.ui.SectionLabel
import com.lingua.app.ui.SoftCard
import com.lingua.app.ui.theme.Brand
import com.lingua.app.ui.theme.InkMuted
import com.lingua.app.ui.theme.InkPrimary
import kotlinx.coroutines.launch

@Composable
fun CacheScreen(nav: NavState) {
    var refresh by remember { mutableIntStateOf(0) }
    var confirmClear by remember { mutableStateOf(false) }
    val storeState by AppGraph.store.state.collectAsState()
    val job by AppGraph.prefetch.job.collectAsState()
    val listRev by AppGraph.registry.listRevision.collectAsState()
    val entries = remember(listRev) { AppGraph.registry.all() }
    // 跟随教材库「在翻哪本」，不再只看正在播放的课程
    val browsingId = storeState.settings.activeCourseId
    val course = remember(browsingId, listRev) {
        AppGraph.registry.get(browsingId) ?: CourseHolder.course
    }
    val variant = storeState.settings.variant
    val units = course.units
    val cachedIds = remember(refresh, course.id, variant) {
        units.associate { it.id to AppGraph.cache.isUnitCached(course.id, it) }
    }
    val cachedCount = cachedIds.values.count { it }

    // 缓存任务结束后刷一次列表状态
    LaunchedEffect(job?.running, job?.done) {
        if (job != null && job?.running == false) refresh++
    }

    Column(Modifier.fillMaxSize()) {
        PageHeader(
            title = "缓存 · ${course.title}",
            subtitle = "$cachedCount / ${units.size} 课离线 · ${formatBytes(AppGraph.cache.courseBytes(course.id))}",
            onBack = { nav.back() },
            actions = {
                IconButton(onClick = {
                    AppGraph.prefetch.cacheInBackground(course.id)
                }) { Icon(Icons.Default.Download, "缓存整门课", tint = Brand) }
                IconButton(onClick = { confirmClear = true }) {
                    Icon(Icons.Default.Delete, "清理全部", tint = InkMuted)
                }
            }
        )

        LazyRow(
            contentPadding = PaddingValues(horizontal = 20.dp),
            horizontalArrangement = Arrangement.spacedBy(8.dp)
        ) {
            items(entries, key = { it.id }) { entry ->
                val active = entry.id == browsingId
                Text(
                    entry.title,
                    fontSize = 12.sp,
                    fontWeight = if (active) FontWeight.SemiBold else FontWeight.Normal,
                    color = if (active) Color.White else InkPrimary,
                    maxLines = 1,
                    modifier = Modifier
                        .clip(RoundedCornerShape(999.dp))
                        .background(if (active) Brand else Color.White)
                        .clickable { AppGraph.store.setActiveCourse(entry.id) }
                        .padding(horizontal = 14.dp, vertical = 8.dp)
                )
            }
        }
        Spacer(Modifier.height(8.dp))

        if (units.isEmpty()) {
            Box(Modifier.fillMaxSize(), contentAlignment = Alignment.Center) {
                Text("课程包未载入", color = InkMuted)
            }
        } else {
            LazyColumn(Modifier.fillMaxSize()) {
                job?.let { j ->
                    item {
                        SoftCard(Modifier.padding(horizontal = 20.dp, vertical = 5.dp)) {
                            Text(
                                if (j.running) {
                                    if (j.textOnly) "正在更新字幕「${j.title}」"
                                    else "正在缓存「${j.title}」"
                                } else {
                                    j.message ?: "缓存结束"
                                },
                                fontSize = 13.sp,
                                fontWeight = FontWeight.SemiBold
                            )
                            Text(
                                "${j.done}/${j.total}" + if (j.currentLabel.isNotBlank() && j.running) " · ${j.currentLabel}" else "",
                                fontSize = 11.sp,
                                color = InkMuted,
                                modifier = Modifier.padding(top = 2.dp)
                            )
                            Spacer(Modifier.height(8.dp))
                            LinearProgressIndicator(
                                progress = { j.fraction },
                                color = Brand,
                                trackColor = Color(0xFFECEEF5),
                                modifier = Modifier.fillMaxWidth().height(4.dp)
                            )
                            if (j.running) {
                                TextButton(onClick = { AppGraph.prefetch.cancel() }) {
                                    Text("停止", fontSize = 11.sp)
                                }
                            }
                        }
                    }
                }
                item {
                    SoftCard(Modifier.padding(horizontal = 20.dp, vertical = 5.dp)) {
                        Text("下载后断网也能播", fontSize = 14.sp, fontWeight = FontWeight.SemiBold)
                    }
                }
                item { SectionLabel("逐课缓存", "${units.size} 课") }
                items(units, key = { it.id }) { u ->
                    val cached = cachedIds[u.id] == true
                    SoftCard(Modifier.padding(horizontal = 20.dp, vertical = 4.dp)) {
                        Row(verticalAlignment = Alignment.CenterVertically) {
                            Column(Modifier.weight(1f)) {
                                Text("%02d · %s".format(u.index, u.title), fontSize = 13.sp, fontWeight = FontWeight.SemiBold)
                                Text(if (cached) "已缓存 · 离线可播" else "未缓存 · 播放时在线获取", fontSize = 11.sp, color = InkMuted)
                            }
                            IconButton(onClick = {
                                if (cached) {
                                    if (PlaybackBus.state.value.courseId == course.id) {
                                        com.lingua.app.ui.UiToast.show("这一课正在播放，先停止播放再删缓存")
                                        return@IconButton
                                    }
                                    AppGraph.cache.clearUnit(course.id, u)
                                } else {
                                    AppGraph.prefetch.cacheUnit(u.id, course.id)
                                }
                                refresh++
                            }) {
                                Icon(
                                    if (cached) Icons.Default.Delete else Icons.Default.Download,
                                    if (cached) "删除缓存" else "下载",
                                    tint = if (cached) InkMuted else Brand
                                )
                            }
                        }
                    }
                }
                item { Spacer(Modifier.height(20.dp)) }
            }
        }
    }

    if (confirmClear) {
        AlertDialog(
            onDismissRequest = { confirmClear = false },
            title = { Text("清空全部缓存") },
            text = {
                Text(
                    "会删除所有课程已下载的音频与字幕，共 ${
                        formatBytes(AppGraph.registry.all().sumOf { AppGraph.cache.courseBytes(it.id) })
                    }（当前课 ${formatBytes(AppGraph.cache.courseBytes(course.id))}）。下次播放需要重新联网获取。"
                )
            },
            confirmButton = {
                TextButton(onClick = {
                    AppGraph.prefetch.cancel()
                    PlayerApi.act { it.clearCache() }
                    refresh++
                    confirmClear = false
                }) { Text("清空") }
            },
            dismissButton = {
                TextButton(onClick = { confirmClear = false }) { Text("取消") }
            }
        )
    }
}

internal fun formatBytes(bytes: Long): String = when {
    bytes < 1024 -> "$bytes B"
    bytes < 1024L * 1024 -> "%.1f KB".format(bytes / 1024f)
    bytes < 1024L * 1024 * 1024 -> "%.1f MB".format(bytes / 1024f / 1024f)
    else -> "%.2f GB".format(bytes / 1024f / 1024f / 1024f)
}

// ---------------- 关于内容 ----------------
