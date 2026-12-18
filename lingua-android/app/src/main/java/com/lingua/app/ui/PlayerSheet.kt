package com.lingua.app.ui

import androidx.compose.animation.core.animate
import androidx.compose.animation.core.tween
import androidx.compose.foundation.ExperimentalFoundationApi
import androidx.compose.foundation.gestures.awaitEachGesture
import androidx.compose.foundation.gestures.awaitFirstDown
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableFloatStateOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.setValue
import androidx.compose.ui.Modifier
import androidx.compose.ui.input.pointer.pointerInput
import androidx.compose.ui.input.pointer.util.VelocityTracker
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Job
import kotlinx.coroutines.launch

/**
 * 播放页像底部抽屉：progress 0 = 只剩迷你条，1 = 铺满全屏。
 * 手指拖动时直接改 progress（跟手），松手再决定补完还是弹回。
 */
class PlayerSheet(private val scope: CoroutineScope) {
    var progress by mutableFloatStateOf(0f)
        private set
    var dragging by mutableStateOf(false)
        private set

    /** 播放页覆盖层的高度（像素），拖动换算进度用。 */
    var heightPx by mutableFloatStateOf(0f)

    /** 根容器在窗口里的 y；迷你条顶边和播放页顶边都相对它算。 */
    var rootYPx by mutableFloatStateOf(0f)

    /** 迷你条顶边 / 底边（相对根容器），播放页从这一条长成整屏。 */
    var barTopPx by mutableFloatStateOf(0f)
    var barBottomPx by mutableFloatStateOf(0f)

    /** 拖动换算用：顶边从迷你条顶边升到屏幕顶，正好等于这段距离。 */
    val travelPx: Float get() = if (barTopPx > 0f) barTopPx else heightPx

    private var job: Job? = null

    fun startDrag() {
        job?.cancel()
        dragging = true
    }

    fun dragTo(fraction: Float) {
        if (heightPx <= 0f) return
        progress = fraction.coerceIn(0f, 1f)
    }

    fun settle(open: Boolean, onSettled: (() -> Unit)? = null) {
        dragging = false
        job?.cancel()
        val target = if (open) 1f else 0f
        job = scope.launch {
            animate(progress, target, animationSpec = tween(260)) { value, _ ->
                progress = value
            }
            onSettled?.invoke()
        }
    }
}

/** 播放页顶部往下拉：页面跟着手指缩回去，松手过阈值就收起，否则弹回。 */
@OptIn(ExperimentalFoundationApi::class)
fun Modifier.pullDownToCollapse(sheet: PlayerSheet, onCollapse: () -> Unit): Modifier =
    this.pointerInput(sheet) {
        awaitEachGesture {
            val down = awaitFirstDown(requireUnconsumed = false)
            val velocityTracker = VelocityTracker()
            velocityTracker.addPosition(down.uptimeMillis, down.position)
            var started = false
            var dy = 0f
            while (true) {
                val event = awaitPointerEvent()
                val change = event.changes.firstOrNull { it.id == down.id } ?: break
                if (!started) {
                    // 只认往下拉；没到 slop 之前不碰事件，按钮点击照常
                    if (change.isConsumed || !change.pressed) break
                    velocityTracker.addPosition(change.uptimeMillis, change.position)
                    dy = change.position.y - down.position.y
                    if (dy <= viewConfiguration.touchSlop) continue
                    started = true
                    sheet.startDrag()
                }
                change.consume()
                if (!change.pressed) break
                velocityTracker.addPosition(change.uptimeMillis, change.position)
                dy = change.position.y - down.position.y
                sheet.dragTo(1f - dy / sheet.travelPx)
            }
            if (!started) return@awaitEachGesture
            val velocity = velocityTracker.calculateVelocity()
            if (sheet.progress <= 0.78f || velocity.y >= 800f) onCollapse() else sheet.settle(true)
        }
    }
