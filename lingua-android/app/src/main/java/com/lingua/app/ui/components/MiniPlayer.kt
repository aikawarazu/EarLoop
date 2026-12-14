package com.lingua.app.ui.components

import android.app.Activity
import android.view.WindowManager
import androidx.compose.foundation.ExperimentalFoundationApi
import androidx.compose.foundation.background
import androidx.compose.foundation.clickable
import androidx.compose.foundation.gestures.awaitEachGesture
import androidx.compose.foundation.gestures.awaitFirstDown
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.automirrored.filled.QueueMusic
import androidx.compose.material.icons.filled.Pause
import androidx.compose.material.icons.filled.PlayArrow
import androidx.compose.material.icons.filled.SkipNext
import androidx.compose.material.icons.filled.SkipPrevious
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.LinearProgressIndicator
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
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
import androidx.compose.ui.geometry.Offset
import androidx.compose.ui.graphics.Brush
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.graphicsLayer
import androidx.compose.ui.input.pointer.pointerInput
import androidx.compose.ui.input.pointer.util.VelocityTracker
import androidx.compose.ui.layout.onGloballyPositioned
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.platform.LocalDensity
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import com.lingua.app.data.store.AppGraph
import com.lingua.app.data.store.StoreState
import com.lingua.app.player.PlayState
import com.lingua.app.player.PlayerApi
import com.lingua.app.ui.NavState
import com.lingua.app.ui.PlayerSheet
import com.lingua.app.ui.screens.resolveLessonSwipe
import com.lingua.app.ui.theme.Brand
import com.lingua.app.ui.theme.BrandSoft
import com.lingua.app.ui.theme.InkMuted
import com.lingua.app.ui.theme.InkPrimary
import kotlin.math.abs

/** 屏幕隐私保护：最近任务预览与截屏都不泄露正在学的内容。 */
@Composable
fun PrivacyEffects(store: StoreState) {
    val context = LocalContext.current
    LaunchedEffect(store.settings.secureScreen) {
        val window = (context as? Activity)?.window ?: return@LaunchedEffect
        if (store.settings.secureScreen) {
            window.setFlags(
                WindowManager.LayoutParams.FLAG_SECURE,
                WindowManager.LayoutParams.FLAG_SECURE
            )
        } else {
            window.clearFlags(WindowManager.LayoutParams.FLAG_SECURE)
        }
    }
}

/**
 * 常驻迷你播放条：任何页面都能看到/控制播放，点整条才进入沉浸播放页。
 * 整条（含三个按钮）都能滑：左右切上一曲 / 下一曲，上滑把播放页跟手拉出来。
 * 冷启动还没起播时，用「上次听到的那一课」顶着，点播放再真正起播。
 * 隐身模式下不显示课名与句子，只保留控件和进度。
 */
@OptIn(ExperimentalFoundationApi::class)
@Composable
fun MiniPlayer(nav: NavState, play: PlayState, store: StoreState, sheet: PlayerSheet) {
    val hidden = store.settings.displayMode == "hidden"
    val hasTimeline = play.segments.isNotEmpty()
    val sentenceAction = store.settings.skipMode == "sentence" && hasTimeline
    val chapterAction = store.settings.skipMode == "chapter" && play.chapters.isNotEmpty()
    val currentLine = play.segments.getOrNull(play.currentSeg)?.en.orEmpty()
    val fraction = if (play.durationMs > 0) {
        (play.positionMs.toFloat() / play.durationMs.toFloat()).coerceIn(0f, 1f)
    } else 0f

    // 冷启动：服务还没起播，播放条先用上次那一课占位
    val idle = play.unitId.isBlank()
    val idleCourseId = store.lastCourseId ?: store.settings.activeCourseId
    val idlePkg = if (idle) AppGraph.registry.get(idleCourseId) else null
    val idleIndex = idlePkg?.units?.indexOfFirst { it.id == store.lastUnitId } ?: -1
    val idleUnit = idlePkg?.units?.getOrNull(idleIndex)
    val idlePrev = idlePkg?.units?.getOrNull(idleIndex - 1)
    val idleNext = idlePkg?.units?.getOrNull(idleIndex + 1)
    val idleTitle = idleUnit?.title.orEmpty()
    val idleLine = if (idleUnit == null) "" else "第 ${store.lastSeg + 1} 句"

    val density = LocalDensity.current
    val swipeThreshold = with(density) { 64.dp.toPx() }
    var dragX by remember(play.unitId) { mutableFloatStateOf(0f) }
    var swiping by remember { mutableStateOf(false) }

    Surface(
        modifier = Modifier
            .onGloballyPositioned {
                val top = it.localToWindow(Offset.Zero).y - sheet.rootYPx
                sheet.barTopPx = top
                sheet.barBottomPx = top + it.size.height
            }
            .graphicsLayer { translationX = dragX * 0.08f },
        color = Color.White,
        shadowElevation = 8.dp
    ) {
        Column {
            Row(
                Modifier
                    .fillMaxWidth()
                    .pointerInput(play.unitId, idleUnit?.id) {
                        awaitEachGesture {
                            val down = awaitFirstDown(requireUnconsumed = false)
                            val velocityTracker = VelocityTracker()
                            velocityTracker.addPosition(down.uptimeMillis, down.position)
                            var horizontal = false
                            var started = false
                            var dx = 0f
                            var dy = 0f
                            while (true) {
                                val event = awaitPointerEvent()
                                val change = event.changes.firstOrNull { it.id == down.id } ?: break
                                if (!started) {
                                    // 没拖动之前不碰事件：短按还是点击，滑动交给别的手势
                                    if (change.isConsumed || !change.pressed) break
                                    velocityTracker.addPosition(change.uptimeMillis, change.position)
                                    dx = change.position.x - down.position.x
                                    dy = change.position.y - down.position.y
                                    val slop = viewConfiguration.touchSlop
                                    if (abs(dx) <= slop && abs(dy) <= slop) continue
                                    horizontal = abs(dx) >= abs(dy)
                                    started = true
                                    swiping = true
                                    if (!horizontal) sheet.startDrag()
                                }
                                change.consume()
                                if (!change.pressed) break
                                velocityTracker.addPosition(change.uptimeMillis, change.position)
                                dx = change.position.x - down.position.x
                                dy = change.position.y - down.position.y
                                if (horizontal) {
                                    dragX = dx.coerceIn(-swipeThreshold * 2f, swipeThreshold * 2f)
                                } else {
                                    sheet.dragTo(-dy / sheet.travelPx)
                                }
                            }
                            if (!started) return@awaitEachGesture
                            val velocity = velocityTracker.calculateVelocity()
                            swiping = false
                            dragX = 0f
                            if (horizontal) {
                                // 左右滑固定切课，不受「切什么」设置影响。
                                val direction = resolveLessonSwipe(dx, velocity.x, swipeThreshold)
                                if (direction != null) {
                                    if (idle) {
                                        val target = if (direction > 0) idleNext else idlePrev
                                        if (target != null) {
                                            PlayerApi.act { it.playFrom(idleCourseId, target.id, 0) }
                                        }
                                    } else {
                                        PlayerApi.act {
                                            if (direction > 0) it.nextLesson() else it.prevLesson()
                                        }
                                    }
                                }
                            } else if (sheet.progress >= 0.2f || velocity.y <= -800f) {
                                nav.openPlayer()
                            } else {
                                sheet.settle(false)
                            }
                        }
                    }
                    .clickable(enabled = !swiping) { nav.openPlayer() }
                    .padding(start = 14.dp, end = 4.dp, top = 7.dp, bottom = 5.dp),
                verticalAlignment = Alignment.CenterVertically
            ) {
                Box(
                    Modifier
                        .size(38.dp)
                        .clip(RoundedCornerShape(11.dp))
                        .background(
                            if (hidden) {
                                Brush.linearGradient(listOf(Color(0xFFE9EBF1), Color(0xFFDADDE6)))
                            } else {
                                Brush.linearGradient(listOf(Brand, BrandSoft))
                            }
                        ),
                    contentAlignment = Alignment.Center
                ) {
                    Icon(
                        Icons.AutoMirrored.Filled.QueueMusic,
                        null,
                        tint = if (hidden) InkMuted else Color.White,
                        modifier = Modifier.size(19.dp)
                    )
                }

                Column(
                    Modifier
                        .weight(1f)
                        .padding(horizontal = 10.dp)
                ) {
                    Text(
                        if (hidden) {
                            " "
                        } else if (idle) {
                            idleTitle
                        } else {
                            currentLine.ifBlank { play.unitTitle.ifBlank { "准备播放" } }
                        },
                        fontSize = 13.sp,
                        fontWeight = FontWeight.SemiBold,
                        color = InkPrimary,
                        maxLines = 1
                    )
                    Text(
                        if (hidden) {
                            " "
                        } else if (idle) {
                            idleLine
                        } else {
                            buildList {
                                if (currentLine.isNotBlank()) add(play.unitTitle)
                                add(
                                    if (hasTimeline) "第 ${play.currentSeg + 1} / ${play.segments.size} 句"
                                    else "整课播放"
                                )
                                add(fmtSpeed(store.settings.speed))
                            }.filter { it.isNotBlank() }.joinToString(" · ")
                        },
                        fontSize = 10.sp,
                        color = InkMuted,
                        maxLines = 1,
                        modifier = Modifier.padding(top = 2.dp)
                    )
                }

                IconButton(
                    onClick = {
                        if (idle) {
                            val target = idlePrev
                            if (target != null) PlayerApi.act { it.playFrom(idleCourseId, target.id, 0) }
                        } else {
                            PlayerApi.act { it.skipPrev() }
                        }
                    }
                ) {
                    Icon(
                        Icons.Default.SkipPrevious,
                        if (!idle && chapterAction) "上一章" else if (!idle && sentenceAction) "上一句" else "上一课",
                        tint = InkPrimary,
                        modifier = Modifier.size(22.dp)
                    )
                }
                HoldDragPicker(
                    options = SKIP_OPTIONS,
                    currentKey = store.settings.skipMode,
                    onPick = { mode ->
                        AppGraph.store.setSettings(store.settings.copy(skipMode = mode))
                    }
                ) { focusLabel ->
                    IconButton(
                        onClick = {
                            if (idle) {
                                val target = idleUnit
                                if (target != null) {
                                    PlayerApi.act {
                                        it.playFrom(idleCourseId, target.id, store.lastSeg)
                                    }
                                }
                            } else {
                                PlayerApi.act { it.toggle() }
                            }
                        }
                    ) {
                        if (focusLabel != null) {
                            Text(
                                focusLabel,
                                fontSize = 16.sp,
                                fontWeight = FontWeight.Bold,
                                color = Brand
                            )
                        } else {
                            Icon(
                                if (play.isPlaying) Icons.Default.Pause else Icons.Default.PlayArrow,
                                if (play.isPlaying) "暂停" else "播放",
                                tint = Brand,
                                modifier = Modifier.size(26.dp)
                            )
                        }
                    }
                }
                IconButton(
                    onClick = {
                        if (idle) {
                            val target = idleNext
                            if (target != null) PlayerApi.act { it.playFrom(idleCourseId, target.id, 0) }
                        } else {
                            PlayerApi.act { it.skipNext() }
                        }
                    }
                ) {
                    Icon(
                        Icons.Default.SkipNext,
                        if (!idle && chapterAction) "下一章" else if (!idle && sentenceAction) "下一句" else "下一课",
                        tint = InkPrimary,
                        modifier = Modifier.size(22.dp)
                    )
                }
            }
            LinearProgressIndicator(
                progress = { fraction },
                color = if (hidden) InkMuted else Brand,
                trackColor = Color(0xFFECEEF5),
                modifier = Modifier.fillMaxWidth().height(2.dp)
            )
        }
    }
}

fun fmtSpeed(speed: Float): String =
    String.format(java.util.Locale.US, "%.2f", speed).trimEnd('0').trimEnd('.') + "×"
