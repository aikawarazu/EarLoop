package com.lingua.app.ui.screens

import androidx.compose.animation.core.LinearEasing
import androidx.compose.animation.core.RepeatMode
import androidx.compose.animation.core.animateFloat
import androidx.compose.animation.core.infiniteRepeatable
import androidx.compose.animation.core.rememberInfiniteTransition
import androidx.compose.animation.core.tween
import androidx.compose.foundation.background
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.ColumnScope
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxHeight
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.itemsIndexed
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.filled.Repeat
import androidx.compose.material3.ExperimentalMaterial3Api
import androidx.compose.material3.Icon
import androidx.compose.material3.ModalBottomSheet
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import com.lingua.app.data.course.Chapter
import com.lingua.app.data.course.Segment
import com.lingua.app.data.store.SubtitleOffset
import com.lingua.app.ui.components.fmtSpeed
import com.lingua.app.ui.theme.PlayerInk
import com.lingua.app.ui.theme.PlayerMuted
import kotlin.math.abs

private val PLAYER_SPEEDS = listOf(0.5f, 0.75f, 1.0f, 1.25f, 1.5f, 1.75f, 2.0f, 2.5f, 3.0f)

@OptIn(ExperimentalMaterial3Api::class)
@Composable
internal fun PlayerBottomSheet(
    title: String,
    subtitle: String? = null,
    onClose: () -> Unit,
    content: @Composable ColumnScope.() -> Unit
) {
    ModalBottomSheet(
        onDismissRequest = onClose,
        containerColor = Color(0xFF141824),
        contentColor = PlayerInk
    ) {
        Column(
            Modifier
                .fillMaxWidth()
                .padding(start = 20.dp, end = 20.dp, bottom = 24.dp)
        ) {
            Text(title, fontSize = 20.sp, fontWeight = FontWeight.SemiBold, color = PlayerInk)
            if (subtitle != null) {
                Text(
                    subtitle,
                    fontSize = 11.sp,
                    lineHeight = 17.sp,
                    color = PlayerMuted,
                    modifier = Modifier.padding(top = 4.dp)
                )
            }
            Spacer(Modifier.height(16.dp))
            content()
        }
    }
}

/** 字幕偏移面板：0.05 秒一档，可连续点，边听边对齐。 */
@Composable
internal fun PlayerSubtitleSheet(
    current: Int,
    onNudge: (Int) -> Unit,
    onReset: () -> Unit,
    onClose: () -> Unit
) {
    PlayerBottomSheet(
        title = "字幕偏移",
        subtitle = "早出现 +，晚出现 −",
        onClose = onClose
    ) {
        Row(
            Modifier
                .fillMaxWidth()
                .padding(bottom = 12.dp),
            horizontalArrangement = Arrangement.spacedBy(8.dp)
        ) {
            OffsetButton("−0.05 s", Modifier.weight(1f)) { onNudge(-1) }
            OffsetButton("归零", Modifier.weight(1f), enabled = current != 0) { onReset() }
            OffsetButton("+0.05 s", Modifier.weight(1f)) { onNudge(1) }
        }
        Text("当前偏移 ${SubtitleOffset.fmt(current)}", fontSize = 14.sp, color = PlayerInk)
    }
}

@Composable
private fun OffsetButton(
    label: String,
    modifier: Modifier = Modifier,
    enabled: Boolean = true,
    onClick: () -> Unit
) {
    Box(
        modifier
            .height(52.dp)
            .clip(RoundedCornerShape(14.dp))
            .background(Color(0xFF22273A))
            .clickable(enabled = enabled, onClick = onClick),
        contentAlignment = Alignment.Center
    ) {
        Text(
            label,
            fontSize = 15.sp,
            fontWeight = FontWeight.SemiBold,
            color = if (enabled) PlayerInk else PlayerMuted.copy(alpha = 0.45f)
        )
    }
}

@Composable
internal fun PlayerSpeedSheet(current: Float, onPick: (Float) -> Unit, onClose: () -> Unit) {
    PlayerBottomSheet(
        title = "播放倍速",
        subtitle = "当前 ${fmtSpeed(current)} · 选择后立即生效",
        onClose = onClose
    ) {
        PLAYER_SPEEDS.chunked(3).forEach { row ->
            Row(
                Modifier.fillMaxWidth().padding(bottom = 8.dp),
                horizontalArrangement = Arrangement.spacedBy(8.dp)
            ) {
                row.forEach { speed ->
                    val active = abs(speed - current) < 0.001f
                    Box(
                        Modifier
                            .weight(1f)
                            .height(48.dp)
                            .clip(RoundedCornerShape(14.dp))
                            .background(if (active) Color(0xFFB9BDF0) else Color(0xFF22273A))
                            .clickable {
                                onPick(speed)
                                onClose()
                            },
                        contentAlignment = Alignment.Center
                    ) {
                        Text(
                            fmtSpeed(speed),
                            fontSize = 14.sp,
                            fontWeight = if (active) FontWeight.Bold else FontWeight.Normal,
                            color = if (active) Color(0xFF10121A) else PlayerInk
                        )
                    }
                }
            }
        }
    }
}

private val CHAPTER_ACCENT = Color(0xFFB9BDF0)

/**
 * 章节列表：点章节直接跳转，左侧按钮切换「循环本章节」。
 * 当前章的序号位换成声波动画，和源站一致。
 */
@Composable
internal fun PlayerChapterSheet(
    chapters: List<Chapter>,
    segments: List<Segment>,
    currentSeg: Int,
    loopChapter: Boolean,
    onPick: (Int) -> Unit,
    onToggleLoop: (Int) -> Unit,
    onClose: () -> Unit
) {
    PlayerBottomSheet(
        title = "章节",
        subtitle = "共 ${chapters.size} 章",
        onClose = onClose
    ) {
        LazyColumn(Modifier.heightIn(max = 420.dp)) {
            itemsIndexed(chapters, key = { i, c -> "$i-${c.startSeg}-${c.endSeg}" }) { i, chapter ->
                val active = chapter.contains(currentSeg)
                val looping = active && loopChapter
                val first = segments.getOrNull(chapter.startSeg)
                val last = segments.getOrNull(chapter.endSeg)
                Row(
                    Modifier.fillMaxWidth().padding(bottom = 8.dp),
                    verticalAlignment = Alignment.CenterVertically
                ) {
                    Box(
                        Modifier
                            .width(40.dp)
                            .height(50.dp)
                            .clip(RoundedCornerShape(12.dp))
                            .background(if (looping) Color(0xFF262C42) else Color.Transparent)
                            .clickable { onToggleLoop(i) },
                        contentAlignment = Alignment.Center
                    ) {
                        Icon(
                            Icons.Default.Repeat,
                            if (looping) "关闭章节循环" else "循环本章节",
                            tint = if (looping) CHAPTER_ACCENT else PlayerMuted,
                            modifier = Modifier.size(18.dp)
                        )
                    }
                    Spacer(Modifier.width(8.dp))
                    Row(
                        Modifier
                            .weight(1f)
                            .height(50.dp)
                            .clip(RoundedCornerShape(10.dp))
                            .background(if (active) Color(0xFF262C42) else Color(0xFF1A1F2D))
                            .clickable { onPick(i) }
                            .padding(horizontal = 10.dp),
                        verticalAlignment = Alignment.CenterVertically
                    ) {
                        Box(Modifier.width(22.dp), contentAlignment = Alignment.Center) {
                            if (active) {
                                PlayingBars(CHAPTER_ACCENT)
                            } else {
                                Text(
                                    "%02d".format(i + 1),
                                    fontSize = 12.sp,
                                    color = PlayerMuted
                                )
                            }
                        }
                        Text(
                            chapter.label.ifBlank { "第 ${i + 1} 章" },
                            fontSize = 14.sp,
                            color = if (active) PlayerInk else PlayerMuted,
                            maxLines = 1,
                            overflow = TextOverflow.Ellipsis,
                            modifier = Modifier.weight(1f).padding(start = 6.dp, end = 12.dp)
                        )
                        if (first != null && last != null) {
                            Text(
                                "${fmtClock(first.startMs)}-${fmtClock(last.endMs)}",
                                fontSize = 10.sp,
                                color = PlayerMuted
                            )
                        }
                    }
                }
            }
        }
    }
}

/** 当前章序号位的声波动画。 */
@Composable
private fun PlayingBars(color: Color) {
    val transition = rememberInfiniteTransition(label = "chapter-playing")
    val peaks = listOf(1f, 0.45f, 0.75f)
    Row(
        verticalAlignment = Alignment.Bottom,
        horizontalArrangement = Arrangement.spacedBy(2.dp),
        modifier = Modifier.height(12.dp)
    ) {
        peaks.forEachIndexed { i, peak ->
            val height by transition.animateFloat(
                initialValue = 0.25f,
                targetValue = peak,
                animationSpec = infiniteRepeatable(
                    animation = tween(durationMillis = 380 + i * 140, easing = LinearEasing),
                    repeatMode = RepeatMode.Reverse
                ),
                label = "bar$i"
            )
            Box(
                Modifier
                    .width(2.5.dp)
                    .fillMaxHeight(height)
                    .background(color, RoundedCornerShape(1.dp))
            )
        }
    }
}

private fun fmtClock(ms: Long): String {
    val total = (ms / 1000).coerceAtLeast(0)
    return "%02d:%02d".format(total / 60, total % 60)
}
