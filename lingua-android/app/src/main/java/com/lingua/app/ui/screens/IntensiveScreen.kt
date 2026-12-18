package com.lingua.app.ui.screens

import androidx.compose.foundation.ExperimentalFoundationApi
import androidx.compose.foundation.background
import androidx.compose.foundation.clickable
import androidx.compose.foundation.combinedClickable
import androidx.compose.foundation.gestures.detectHorizontalDragGestures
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
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.verticalScroll
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.automirrored.filled.ArrowBack
import androidx.compose.material.icons.automirrored.filled.List
import androidx.compose.material.icons.filled.Pause
import androidx.compose.material.icons.filled.PlayArrow
import androidx.compose.material.icons.filled.Replay
import androidx.compose.material.icons.filled.SkipNext
import androidx.compose.material.icons.filled.SkipPrevious
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.LinearProgressIndicator
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableFloatStateOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.graphicsLayer
import androidx.compose.ui.hapticfeedback.HapticFeedbackType
import androidx.compose.ui.input.pointer.pointerInput
import androidx.compose.ui.input.pointer.util.VelocityTracker
import androidx.compose.ui.platform.LocalDensity
import androidx.compose.ui.platform.LocalHapticFeedback
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextAlign
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import com.lingua.app.data.store.AppGraph
import com.lingua.app.data.store.StoreState
import com.lingua.app.player.PlayState
import com.lingua.app.player.PlayerApi
import com.lingua.app.ui.NavState
import com.lingua.app.ui.PlayerSheet
import com.lingua.app.ui.Screen
import com.lingua.app.ui.UiToast
import com.lingua.app.ui.pullDownToCollapse
import com.lingua.app.ui.components.fmtSpeed
import com.lingua.app.ui.theme.DarkPlayerColors
import com.lingua.app.ui.theme.PlayerBg
import com.lingua.app.ui.theme.PlayerCard
import com.lingua.app.ui.theme.PlayerInk
import com.lingua.app.ui.theme.PlayerMuted
import kotlin.math.abs

/**
 * 精听模式：显示当前句或语义段，点句播放，横滑切课。
 */
@OptIn(ExperimentalFoundationApi::class)
@Composable
fun IntensiveScreen(nav: NavState, store: StoreState, play: PlayState, sheet: PlayerSheet) {
    MaterialTheme(colorScheme = DarkPlayerColors) {
        val segments = play.segments
        val chapterAction = store.settings.skipMode == "chapter" && play.chapters.isNotEmpty()
        val granularity = store.settings.subGranularity
        val chapter = remember(play.chapters, play.currentSeg) {
            play.chapters.firstOrNull { it.contains(play.currentSeg) }
        }
        val range = if (granularity == "chapter" && chapter != null) {
            chapter.startSeg..chapter.endSeg
        } else {
            play.currentSeg..play.currentSeg
        }
        val chapterNumber = play.chapters.indexOf(chapter) + 1
        var showSpeed by remember { mutableStateOf(false) }
        var dragX by remember { mutableFloatStateOf(0f) }
        var swiping by remember { mutableStateOf(false) }
        val haptics = LocalHapticFeedback.current
        val swipeThreshold = with(LocalDensity.current) { 64.dp.toPx() }
        LaunchedEffect(play.unitId) {
            swiping = false
            dragX = 0f
        }

        Column(
            Modifier
                .fillMaxSize()
                .background(PlayerBg)
        ) {
            // 顶栏 56dp
            Row(
                Modifier
                    .fillMaxWidth()
                    .height(56.dp)
                    .pullDownToCollapse(sheet) { sheet.settle(false) { nav.back() } }
                    .padding(horizontal = 4.dp),
                verticalAlignment = Alignment.CenterVertically
            ) {
                IconButton(onClick = { sheet.settle(false) { nav.back() } }) {
                    Icon(Icons.AutoMirrored.Filled.ArrowBack, "返回", tint = PlayerInk)
                }
                Column(Modifier.weight(1f)) {
                    Text(
                        play.unitTitle.ifBlank { "准备播放" },
                        fontSize = 15.sp,
                        fontWeight = FontWeight.SemiBold,
                        color = PlayerInk,
                        maxLines = 1
                    )
                    Text(
                        when {
                            segments.isEmpty() -> "精听"
                            granularity == "chapter" && chapter != null ->
                                "精听 · 第 $chapterNumber / ${play.chapters.size} 章"
                            else -> "精听 · 第 ${play.currentSeg + 1} / ${segments.size} 句"
                        },
                        fontSize = 10.sp,
                        color = PlayerMuted
                    )
                }
                if (play.chapters.isNotEmpty()) {
                    TextButton(onClick = {
                        AppGraph.store.setSettings(
                            store.settings.copy(
                                subGranularity = if (granularity == "chapter") "sentence" else "chapter"
                            )
                        )
                    }) {
                        Text(
                            if (granularity == "chapter") "逐句" else "章节",
                            fontSize = 11.sp,
                            color = Color(0xFFB9BDF0)
                        )
                    }
                }
                TextButton(onClick = { showSpeed = true }) {
                    Text(fmtSpeed(store.settings.speed), fontSize = 14.sp, color = PlayerMuted)
                }
            }

            if (segments.isEmpty()) {
                Box(Modifier.weight(1f).fillMaxWidth(), contentAlignment = Alignment.Center) {
                    Text("这一课没有逐句字幕，无法精听", fontSize = 13.sp, color = PlayerMuted)
                }
            } else {
                Box(
                    Modifier
                        .weight(1f)
                        .fillMaxWidth()
                        .pointerInput(play.unitId, swipeThreshold) {
                            val velocityTracker = VelocityTracker()
                            detectHorizontalDragGestures(
                                onDragStart = {
                                    velocityTracker.resetTracking()
                                    dragX = 0f
                                    swiping = true
                                },
                                onHorizontalDrag = { change, delta ->
                                    change.consume()
                                    velocityTracker.addPosition(change.uptimeMillis, change.position)
                                    dragX = (dragX + delta).coerceIn(-swipeThreshold * 2f, swipeThreshold * 2f)
                                },
                                onDragEnd = {
                                    val direction = resolveLessonSwipe(
                                        dragX,
                                        velocityTracker.calculateVelocity().x,
                                        swipeThreshold
                                    )
                                    swiping = false
                                    dragX = 0f
                                    if (direction != null) {
                                        PlayerApi.act {
                                            if (direction > 0) it.nextLesson() else it.prevLesson()
                                        }
                                    }
                                },
                                onDragCancel = {
                                    swiping = false
                                    dragX = 0f
                                }
                            )
                        },
                    contentAlignment = Alignment.Center
                ) {
                    Box(
                        Modifier
                            .fillMaxSize()
                            .padding(horizontal = 18.dp, vertical = 6.dp)
                            .graphicsLayer { translationX = dragX * 0.04f },
                        contentAlignment = Alignment.Center
                    ) {
                        Column(
                            Modifier
                                .fillMaxWidth()
                                .clip(RoundedCornerShape(20.dp))
                                .background(Color(0xFF262C42))
                                .verticalScroll(rememberScrollState())
                                .padding(22.dp)
                        ) {
                            Row(
                                Modifier.fillMaxWidth(),
                                verticalAlignment = Alignment.CenterVertically
                            ) {
                                Text(
                                    if (granularity == "chapter" && chapter != null) {
                                        "第 $chapterNumber 章 · ${chapter.count} 句"
                                    } else {
                                        "第 ${play.currentSeg + 1} 句"
                                    },
                                    fontSize = 10.sp,
                                    color = PlayerMuted
                                )
                                Spacer(Modifier.weight(1f))
                                val first = segments.getOrNull(range.first)
                                val last = segments.getOrNull(range.last)
                                if (first != null && last != null) {
                                    Text(
                                        "${fmtClock(first.startMs)} · ${((last.endMs - first.startMs) / 1000.0)}s",
                                        fontSize = 10.sp,
                                        color = PlayerMuted
                                    )
                                }
                            }
                            range
                                .filter { it in segments.indices }
                                .forEach { i ->
                                    val s = segments[i]
                                    val active = i == play.currentSeg
                                    Column(
                                        Modifier
                                            .fillMaxWidth()
                                            .clip(RoundedCornerShape(12.dp))
                                            .clickable {
                                                PlayerApi.act {
                                                    if (active) it.toggle() else it.playSegment(i)
                                                }
                                            }
                                            .padding(vertical = 12.dp)
                                    ) {
                                        Text(
                                            "${i + 1}",
                                            fontSize = 9.sp,
                                            color = if (active) Color(0xFFB9BDF0) else PlayerMuted
                                        )
                                        if (store.settings.subtitleDisplay != "zh") {
                                            Text(
                                                s.en,
                                                fontSize = if (active) 23.sp else 17.sp,
                                                fontWeight = if (active) FontWeight.Bold else FontWeight.Normal,
                                                color = if (active) PlayerInk else PlayerMuted,
                                                lineHeight = if (active) 31.sp else 25.sp,
                                                textAlign = TextAlign.Start,
                                                modifier = Modifier.padding(top = 3.dp)
                                            )
                                        }
                                        if (store.settings.subtitleDisplay != "en" && s.zh.isNotBlank()) {
                                            Text(
                                                s.zh,
                                                fontSize = 15.sp,
                                                color = if (active) Color(0xFFB9BDF0)
                                                else PlayerMuted.copy(alpha = 0.65f),
                                                lineHeight = 22.sp,
                                                modifier = Modifier.padding(top = 8.dp)
                                            )
                                        }
                                    }
                                }
                        }
                    }
                    if (swiping && abs(dragX) > swipeThreshold * 0.55f) {
                        Text(
                            if (dragX < 0f) "松开 · 下一课" else "松开 · 上一课",
                            fontSize = 11.sp,
                            color = Color(0xFFB9BDF0),
                            modifier = Modifier
                                .align(if (dragX < 0f) Alignment.CenterEnd else Alignment.CenterStart)
                                .background(PlayerCard, RoundedCornerShape(12.dp))
                                .padding(horizontal = 10.dp, vertical = 8.dp)
                        )
                    }
                }
            }

            // 整课进度条
            val duration = play.durationMs.coerceAtLeast(1L)
            LinearProgressIndicator(
                progress = { (play.positionMs.toFloat() / duration).coerceIn(0f, 1f) },
                color = MaterialTheme.colorScheme.primary,
                trackColor = Color(0xFF30364A),
                modifier = Modifier
                    .fillMaxWidth()
                    .padding(horizontal = 18.dp)
                    .height(2.dp)
            )

            Column(
                Modifier
                    .fillMaxWidth()
                    .clip(RoundedCornerShape(topStart = 22.dp, topEnd = 22.dp))
                    .background(PlayerCard)
                    .padding(horizontal = 12.dp, vertical = 6.dp)
            ) {
                Row(
                    Modifier.fillMaxWidth().height(64.dp),
                    verticalAlignment = Alignment.CenterVertically,
                    horizontalArrangement = Arrangement.SpaceEvenly
                ) {
                    IntensiveControl(
                        icon = Icons.Default.Replay,
                        label = "−5 秒",
                        onClick = {
                            PlayerApi.act {
                                it.seekTo((play.positionMs - 5_000L).coerceAtLeast(0L))
                            }
                        }
                    )
                    IntensiveControl(
                        icon = Icons.Default.SkipPrevious,
                        label = if (chapterAction) "上一章" else "上一句",
                        enabled = segments.isNotEmpty(),
                        onClick = { PlayerApi.act { it.skipPrev() } },
                        onLongClick = {
                            if (segments.isNotEmpty()) {
                                haptics.performHapticFeedback(HapticFeedbackType.LongPress)
                                PlayerApi.act { it.skipPrev(forceLesson = true) }
                            }
                        }
                    )
                    Box(
                        Modifier
                            .size(58.dp)
                            .clip(CircleShape)
                            .background(MaterialTheme.colorScheme.primary)
                            .clickable { PlayerApi.act { it.toggle() } },
                        contentAlignment = Alignment.Center
                    ) {
                        Icon(
                            if (play.isPlaying) Icons.Default.Pause else Icons.Default.PlayArrow,
                            if (play.isPlaying) "暂停" else "播放",
                            tint = Color(0xFF10121A),
                            modifier = Modifier.size(30.dp)
                        )
                    }
                    IntensiveControl(
                        icon = Icons.Default.SkipNext,
                        label = if (chapterAction) "下一章" else "下一句",
                        enabled = segments.isNotEmpty(),
                        onClick = { PlayerApi.act { it.skipNext() } },
                        onLongClick = {
                            if (segments.isNotEmpty()) {
                                haptics.performHapticFeedback(HapticFeedbackType.LongPress)
                                PlayerApi.act { it.skipNext(forceLesson = true, wrapAtEnd = true) }
                            }
                        }
                    )
                    IntensiveControl(
                        icon = Icons.AutoMirrored.Filled.List,
                        label = "正文",
                        onClick = { nav.go(Screen.Player) }
                    )
                }
            }
        }

        if (showSpeed) {
            PlayerSpeedSheet(
                current = store.settings.speed,
                onPick = { speed -> PlayerApi.act { it.setSpeed(speed) } },
                onClose = { showSpeed = false }
            )
        }
    }
}

@OptIn(ExperimentalFoundationApi::class)
@Composable
private fun IntensiveControl(
    icon: androidx.compose.ui.graphics.vector.ImageVector,
    label: String,
    enabled: Boolean = true,
    onClick: () -> Unit,
    onLongClick: (() -> Unit)? = null
) {
    val tint = if (enabled) PlayerInk else PlayerMuted.copy(alpha = 0.35f)
    Column(
        horizontalAlignment = Alignment.CenterHorizontally,
        verticalArrangement = Arrangement.Center,
        modifier = Modifier
            .size(width = 58.dp, height = 56.dp)
            .clip(RoundedCornerShape(14.dp))
            .combinedClickable(
                enabled = enabled,
                onClick = onClick,
                onLongClick = onLongClick
            )
    ) {
        Icon(icon, label, tint = tint, modifier = Modifier.size(22.dp))
        Spacer(Modifier.height(3.dp))
        Text(
            label,
            fontSize = 9.sp,
            color = if (enabled) PlayerMuted else PlayerMuted.copy(alpha = 0.35f),
            maxLines = 1
        )
    }
}

private fun fmtClock(ms: Long): String {
    val total = (ms / 1000).coerceAtLeast(0)
    return "%02d:%02d".format(total / 60, total % 60)
}
