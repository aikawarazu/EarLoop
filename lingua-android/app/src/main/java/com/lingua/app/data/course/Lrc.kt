package com.lingua.app.data.course


/** 一句字幕。时间轴由 LRC 直接解析，endMs 取下一句起点减 20ms（末句用音频时长兜底）。 */
data class Segment(
    val index: Int,
    val startMs: Long,
    val endMs: Long,
    val en: String,
    val zh: String
) {
    val text: String get() = if (zh.isBlank()) en else "$en | $zh"
}

/**
 * 解析资源站自带的 LRC（[mm:ss.xx]英文 | 中文）。
 * 纯 Kotlin，不依赖 Android，便于 JVM 单元测试。
 */
object LrcParser {
    private val TIME = Regex("""\[(\d{1,3}):(\d{1,2})(?:[.:](\d{1,3}))?\]""")
    private val BILINGUAL_SEPARATOR = Regex("""\s*\|\s*""")

    fun parse(text: String, durationMs: Long = 0L): List<Segment> {
        val rows = mutableListOf<Pair<Long, String>>()
        text.lineSequence().forEach { line ->
            val tags = TIME.findAll(line).toList()
            if (tags.isEmpty()) return@forEach
            val body = line.substring(tags.last().range.last + 1).trim()
            if (body.isBlank()) return@forEach
            for (m in tags) {
                val minutes = m.groupValues[1].toLongOrNull() ?: continue
                val seconds = m.groupValues[2].toLongOrNull() ?: continue
                val frac = m.groupValues[3]
                val fracMs = when {
                    frac.isEmpty() -> 0L
                    frac.length == 1 -> frac.toLong() * 100L
                    frac.length == 2 -> frac.toLong() * 10L
                    else -> frac.take(3).toLong()
                }
                rows += minutes * 60_000L + seconds * 1000L + fracMs to body
            }
        }
        if (rows.isEmpty()) return emptyList()

        val sorted = rows.sortedBy { it.first }
        val result = mutableListOf<Segment>()
        sorted.forEachIndexed { i, (start, body) ->
            val end = if (i + 1 < sorted.size) {
                sorted[i + 1].first - 20L
            } else {
                if (durationMs > start) durationMs else start + 4_000L
            }
            if (end <= start) return@forEachIndexed
            val parts = body.split(BILINGUAL_SEPARATOR)
            val en = parts.first().trim()
            val zh = parts.drop(1).joinToString(" | ") { it.trim() }
            result += Segment(result.size, start, end, en, zh)
        }
        return result
    }

    fun fitMediaDuration(segments: List<Segment>, durationMs: Long): List<Segment> {
        if (segments.isEmpty() || durationMs <= 0L) return segments
        val last = segments.last()
        if (durationMs <= last.startMs + 200L || last.endMs == durationMs) return segments
        return segments.dropLast(1) + last.copy(endMs = durationMs)
    }

    /**
     * 整体平移字幕时间轴，用于「字幕偏移」设置：
     * [offsetMs] > 0 表示字幕整体变晚（延后出现），< 0 表示提前。
     * 只改 startMs / endMs，句子顺序与文本不动；负偏移撞到 0 时夹住，
     * 并保证每句至少 200ms，避免 end <= start 让句尾判定失真。
     */
    fun shift(segments: List<Segment>, offsetMs: Long): List<Segment> {
        if (offsetMs == 0L || segments.isEmpty()) return segments
        return segments.map { s ->
            val start = (s.startMs + offsetMs).coerceAtLeast(0L)
            val end = (s.endMs + offsetMs).coerceAtLeast(start + 200L)
            s.copy(startMs = start, endMs = end)
        }
    }

    fun segmentAt(segments: List<Segment>, positionMs: Long): Int {
        if (segments.isEmpty()) return 0
        var lo = 0
        var hi = segments.size - 1
        while (lo < hi) {
            val mid = (lo + hi + 1) / 2
            if (segments[mid].startMs <= positionMs) lo = mid else hi = mid - 1
        }
        return lo
    }
}
