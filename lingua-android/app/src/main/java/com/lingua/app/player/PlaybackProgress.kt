package com.lingua.app.player

import androidx.media3.common.Player
import com.lingua.app.data.store.Ref

/**
 * 起播位置只由 scope 决定：
 * - ref 自带句子（>=0）永远优先，这是点某一句 / 某一条队列项的明确意图；
 * - learn 用全局学习进度，且必须课程与单元都一致，否则不同课的 u001 会串味；
 * - pl:* 用播单自己的进度，没有记录就用第 1 句，绝不继承 learn。
 */
internal fun resolveStartSeg(
    ref: Ref,
    scope: String,
    learnCourseId: String?,
    learnUnitId: String?,
    learnSeg: Int,
    playlistSeg: Int
): Int = when {
    ref.seg >= 0 -> ref.seg
    scope == "learn" && learnCourseId == ref.courseId && learnUnitId == ref.unitId ->
        learnSeg.coerceAtLeast(0)
    scope.startsWith("pl:") -> playlistSeg.coerceAtLeast(0)
    else -> 0
}

/**
 * 从列表点播时定位到第几条：用上次在该列表播到的 ref 在 refs 里找下标。
 *
 * - 没有记录、或 ref 已被移出列表（找不到）时回退到调用方给的起点（通常是 0）；
 * - 找到时返回它的下标，随后 [resolveStartSeg] 再用句级进度定位到那一条的第几句，
 *   两者叠加即「从上次停止的位置续播」。
 */
internal fun resolveResumeIndex(refs: List<Ref>, lastRef: String?, fallback: Int): Int {
    if (lastRef.isNullOrBlank()) return fallback.coerceAtLeast(0)
    val idx = refs.indexOfFirst { "${it.courseId}|${it.unitId}" == lastRef }
    return if (idx >= 0) idx else fallback.coerceAtLeast(0)
}

/**
 * 只有明确开了循环 / 逐句暂停，才允许用 STATE_ENDED 兜末句判定。
 * 顺序播放播完后若仍按 ENDED 判定，就会反复 seek 回末句，表现为卡住循环。
 */
internal fun shouldUseEndedTail(
    looping: Boolean,
    playbackState: Int,
    playWhenReady: Boolean
): Boolean = looping && playbackState == Player.STATE_ENDED && playWhenReady

/** seek 落位后是否恢复播放：音频已结束时不能再用旧位置把这一课拉起来。 */
internal fun shouldResumeAfterSeek(shouldPlay: Boolean, playbackState: Int): Boolean =
    shouldPlay && playbackState != Player.STATE_ENDED

/**
 * 刚播完一课、下一个队列项又是同一课时，必须从第 1 句开始：
 * 这是新一轮（例如复习任务），不能沿用刚结束那次的末句进度。
 */
internal fun shouldRestartFromBeginning(
    lessonFinished: Boolean,
    finishedCourseId: String,
    finishedUnitId: String?,
    courseId: String,
    unitId: String
): Boolean = lessonFinished &&
    finishedCourseId == courseId &&
    finishedUnitId == unitId

/**
 * 列表循环 = 顺序播完队列后才回到第一条。
 * 不能在还有下一条时就回绕，否则每次播完都跳回第一课。
 */
internal fun shouldLoopQueueAtEnd(
    loopMode: String,
    hasQueue: Boolean,
    hasNextInQueue: Boolean
): Boolean = loopMode == "queue" && hasQueue && !hasNextInQueue

/** 整课播完后要做什么。抽成纯函数，避免「列表循环 + 无显式队列」再被误判成重播当前课。 */
internal enum class EndOfLessonAction {
    NONE, RESTART_LESSON, NEXT_QUEUE_ITEM, LOOP_QUEUE, BOUNDARY, NEXT_LESSON, PAUSE
}

internal fun endOfLessonAction(
    loopMode: String,
    hasQueue: Boolean,
    hasNextInQueue: Boolean,
    sentenceMode: Boolean,
    hasSegments: Boolean
): EndOfLessonAction = when {
    loopMode == "sentence" && hasSegments -> EndOfLessonAction.NONE
    loopMode == "lesson" -> EndOfLessonAction.RESTART_LESSON
    hasNextInQueue -> EndOfLessonAction.NEXT_QUEUE_ITEM
    shouldLoopQueueAtEnd(loopMode, hasQueue, hasNextInQueue) -> EndOfLessonAction.LOOP_QUEUE
    hasQueue -> EndOfLessonAction.BOUNDARY
    // 列表循环但没有显式队列：UI 展示的是当前教材全部单元，按教材顺序推进并回绕。
    loopMode == "queue" -> EndOfLessonAction.NEXT_LESSON
    loopMode == "off" && !sentenceMode -> EndOfLessonAction.NEXT_LESSON
    else -> EndOfLessonAction.PAUSE
}
