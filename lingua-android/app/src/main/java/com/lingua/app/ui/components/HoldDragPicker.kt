package com.lingua.app.ui.components

import androidx.compose.animation.core.animateFloatAsState
import androidx.compose.animation.core.tween
import androidx.compose.foundation.ExperimentalFoundationApi
import androidx.compose.foundation.background
import androidx.compose.foundation.gestures.awaitEachGesture
import androidx.compose.foundation.gestures.awaitFirstDown
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableFloatStateOf
import androidx.compose.runtime.mutableIntStateOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.geometry.Offset
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.graphicsLayer
import androidx.compose.ui.hapticfeedback.HapticFeedbackType
import androidx.compose.ui.input.pointer.PointerEventTimeoutCancellationException
import androidx.compose.ui.input.pointer.pointerInput
import androidx.compose.ui.layout.onGloballyPositioned
import androidx.compose.ui.platform.LocalDensity
import androidx.compose.ui.platform.LocalHapticFeedback
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.unit.Dp
import androidx.compose.ui.unit.IntOffset
import androidx.compose.ui.unit.IntSize
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import androidx.compose.ui.window.Popup
import kotlinx.coroutines.withTimeout
import kotlin.math.abs
import kotlin.math.roundToInt

data class HoldOption(val key: String, val label: String)

/** 「上一首 / 下一首」切什么：句 / 章 / 课。播放页和迷你条共用。 */
internal val SKIP_OPTIONS = listOf(
    HoldOption("sentence", "句"),
    HoldOption("chapter", "章"),
    HoldOption("lesson", "课")
)

/**
 * 按住拖选：按住 [content] 满 [holdMs] 弹出选项条，焦点默认在当前项，
 * 左右拖动换档，松手确认；手指还在按钮上松手 = 不改。
 * 没到时间就移动或松手 = 普通点击 / 拖动，不拦截。
 */
@OptIn(ExperimentalFoundationApi::class)
@Composable
fun HoldDragPicker(
    options: List<HoldOption>,
    currentKey: String,
    onPick: (String) -> Unit,
    modifier: Modifier = Modifier,
    holdMs: Long = 350L,
    step: Dp = 52.dp,
    content: @Composable (focusLabel: String?) -> Unit
) {
    val density = LocalDensity.current
    val haptics = LocalHapticFeedback.current
    val stepPx = with(density) { step.toPx() }
    val itemSize = 48.dp
    val gap = 4.dp
    val pad = 6.dp
    val menuWidth = with(density) {
        (itemSize * options.size + gap * (options.size - 1) + pad * 2).toPx()
    }
    val menuHeight = with(density) { (itemSize + pad * 2).toPx() }
    val liftPx = with(density) { 12.dp.toPx() }
    val followPx = with(density) { 16.dp.toPx() }

    val currentIndex = options.indexOfFirst { it.key == currentKey }.coerceAtLeast(0)
    var open by remember { mutableStateOf(false) }
    var focus by remember { mutableIntStateOf(currentIndex) }
    var dragPx by remember { mutableFloatStateOf(0f) }
    var parentOrigin by remember { mutableStateOf(Offset.Zero) }
    var anchorOrigin by remember { mutableStateOf(Offset.Zero) }
    var anchorSize by remember { mutableStateOf(IntSize.Zero) }

    Box(modifier.onGloballyPositioned { parentOrigin = it.localToWindow(Offset.Zero) }) {
        Box(
            Modifier
                .onGloballyPositioned {
                    anchorOrigin = it.localToWindow(Offset.Zero)
                    anchorSize = it.size
                }
                .pointerInput(options, currentKey) {
                    awaitEachGesture {
                        val down = awaitFirstDown(requireUnconsumed = false)
                        var held = false
                        var aborted = false
                        try {
                            withTimeout(holdMs) {
                                while (true) {
                                    val event = awaitPointerEvent()
                                    val change = event.changes.firstOrNull { it.id == down.id }
                                    if (change == null || !change.pressed || change.isConsumed) {
                                        aborted = true
                                        break
                                    }
                                    val dx = change.position.x - down.position.x
                                    val dy = change.position.y - down.position.y
                                    val slop = viewConfiguration.touchSlop
                                    if (abs(dx) > slop || abs(dy) > slop) {
                                        aborted = true
                                        break
                                    }
                                }
                            }
                        } catch (_: PointerEventTimeoutCancellationException) {
                            held = true
                        }
                        if (!held || aborted) return@awaitEachGesture

                        var index = currentIndex
                        focus = index
                        dragPx = 0f
                        open = true
                        haptics.performHapticFeedback(HapticFeedbackType.LongPress)
                        var picked: String? = null
                        while (true) {
                            val event = awaitPointerEvent()
                            val change = event.changes.firstOrNull { it.id == down.id } ?: break
                            change.consume()
                            val dx = change.position.x - down.position.x
                            index = (currentIndex + (dx / stepPx).roundToInt())
                                .coerceIn(0, options.lastIndex)
                            focus = index
                            dragPx = dx
                            if (!change.pressed) {
                                val inside = change.position.x in 0f..size.width.toFloat() &&
                                    change.position.y in 0f..size.height.toFloat()
                                if (!inside) picked = options[index].key
                                break
                            }
                        }
                        open = false
                        dragPx = 0f
                        picked?.let(onPick)
                    }
                }
        ) {
            content(if (open) options[focus].label else null)
        }

        if (open) {
            Popup(
                offset = IntOffset(
                    (anchorOrigin.x - parentOrigin.x + anchorSize.width / 2f - menuWidth / 2f)
                        .roundToInt(),
                    (anchorOrigin.y - parentOrigin.y - menuHeight - liftPx).roundToInt()
                )
            ) {
                Row(
                    Modifier
                        .graphicsLayer {
                            translationX = (dragPx * 0.3f).coerceIn(-followPx, followPx)
                        }
                        .clip(RoundedCornerShape(999.dp))
                        .background(Color(0xF8181E2E))
                        .padding(pad),
                    horizontalArrangement = Arrangement.spacedBy(gap)
                ) {
                    options.forEachIndexed { i, option ->
                        val scale by animateFloatAsState(
                            targetValue = if (i == focus) 1.2f else 1f,
                            animationSpec = tween(120),
                            label = "holdOptionScale"
                        )
                        Box(
                            Modifier
                                .size(itemSize)
                                .graphicsLayer { scaleX = scale; scaleY = scale }
                                .clip(CircleShape)
                                .background(
                                    if (i == focus) Color(0xFFB9BDF0) else Color.Transparent
                                ),
                            contentAlignment = Alignment.Center
                        ) {
                            Text(
                                option.label,
                                fontSize = 14.sp,
                                fontWeight = if (i == focus) FontWeight.Bold else FontWeight.Normal,
                                color = if (i == focus) Color(0xFF10121A) else Color(0xFF8A90A6)
                            )
                        }
                    }
                }
            }
        }
    }
}
