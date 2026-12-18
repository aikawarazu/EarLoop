package com.lingua.app.ui.screens

import com.lingua.app.data.course.Chapter
import kotlin.math.abs

fun resolveLessonSwipe(
    distancePx: Float,
    velocityPx: Float,
    thresholdPx: Float
): Int? {
    if (thresholdPx <= 0f) return null
    val committed = abs(distancePx) >= thresholdPx
    val flung = abs(distancePx) >= thresholdPx * 0.25f && abs(velocityPx) >= 1_200f
    if (!committed && !flung) return null
    return if (distancePx < 0f || (distancePx == 0f && velocityPx < 0f)) 1 else -1
}

fun sentenceNavigationTarget(current: Int, count: Int, next: Boolean): Int? {
    if (count <= 0) return null
    val target = current + if (next) 1 else -1
    return target.takeIf { it in 0 until count }
}

data class TranscriptRow(
    val sentenceIndex: Int = -1,
    val chapter: Chapter? = null,
    val startsChapter: Boolean = false
)

fun transcriptRows(
    sentenceCount: Int,
    chapters: List<Chapter>,
    granularity: String
): List<TranscriptRow> {
    if (granularity != "chapter" || chapters.isEmpty()) {
        return (0 until sentenceCount).map { TranscriptRow(sentenceIndex = it) }
    }
    return buildList {
        chapters.forEach { chapter ->
            add(TranscriptRow(chapter = chapter, startsChapter = true))
            for (index in chapter.startSeg..chapter.endSeg) {
                add(TranscriptRow(sentenceIndex = index, chapter = chapter))
            }
        }
    }
}

/** 字幕行时间：普通模式只显示起点；精确模式显示起止毫秒区间。 */
fun subtitleTimeLabel(startMs: Long, endMs: Long, precise: Boolean): String {
    val start = formatMilliClock(startMs)
    return if (precise) "$start → ${formatMilliClock(endMs)}" else start
}

private fun formatMilliClock(ms: Long): String {
    val total = ms.coerceAtLeast(0L)
    return "%02d:%02d.%03d".format(total / 60_000, (total / 1_000) % 60, total % 1_000)
}

fun initialAbRange(
    positionMs: Long,
    durationMs: Long,
    sentenceStartMs: Long? = null,
    sentenceEndMs: Long? = null
): LongRange? {
    if (durationMs <= 0L) return null
    val sentenceStart = sentenceStartMs ?: Long.MIN_VALUE
    val sentenceEnd = sentenceEndMs ?: Long.MIN_VALUE
    if (sentenceStart >= 0L && sentenceEnd > sentenceStart && sentenceEnd <= durationMs) {
        return sentenceStart..sentenceEnd
    }
    val start = (positionMs - 2_000L)
        .coerceIn(0L, (durationMs - 8_000L).coerceAtLeast(0L))
    val end = (start + 8_000L).coerceAtMost(durationMs)
    return if (end > start) start..end else null
}

fun shouldExitAbRange(positionMs: Long, abStartMs: Long, abEndMs: Long): Boolean =
    abStartMs >= 0L && abEndMs > abStartMs && (positionMs < abStartMs || positionMs >= abEndMs)

data class AbProgressLayers(val start: Float, val end: Float, val played: Float)

fun abProgressFractions(
    positionMs: Long,
    durationMs: Long,
    abStartMs: Long,
    abEndMs: Long
): AbProgressLayers? {
    if (durationMs <= 0L || abStartMs < 0L || abEndMs <= abStartMs) return null
    val start = (abStartMs.toFloat() / durationMs).coerceIn(0f, 1f)
    val end = (abEndMs.toFloat() / durationMs).coerceIn(start, 1f)
    val played = ((positionMs.coerceIn(abStartMs, abEndMs) - abStartMs).toFloat() /
        (abEndMs - abStartMs)).coerceIn(0f, 1f)
    return AbProgressLayers(start, end, played)
}
