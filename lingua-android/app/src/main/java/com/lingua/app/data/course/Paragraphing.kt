package com.lingua.app.data.course


/** 大章：连续句子 [startSeg, endSeg]（闭区间），带 AI 生成的标题。 */
data class Chapter(val startSeg: Int, val endSeg: Int, val label: String) {
    val count: Int get() = endSeg - startSeg + 1
    fun contains(seg: Int): Boolean = seg in startSeg..endSeg
}

/**
 * 章节划分：优先用生成阶段写入的 chapters；没有数据时按 chapterMinutes 时长兜底。
 * 与段落循环共用同一套句子索引，切章 = 跳到目标章第一句。
 */
object Chaptering {
    fun build(segments: List<Segment>, config: Segmentation?): List<Chapter> {
        if (segments.isEmpty()) return emptyList()
        val cfg = config ?: Segmentation()
        val explicit = cfg.chapters
        if (covers(explicit, segments.size)) {
            return explicit.mapIndexed { i, c ->
                Chapter(c.startSeg, c.endSeg - 1, c.label.ifBlank { "第 ${i + 1} 章" })
            }
        }
        return auto(segments, cfg.chapterMinutes)
    }

    private fun covers(chapters: List<ChapterRange>, total: Int): Boolean {
        if (chapters.isEmpty()) return false
        var cursor = 0
        for (c in chapters) {
            if (c.startSeg != cursor || c.endSeg <= c.startSeg || c.endSeg > total) return false
            cursor = c.endSeg
        }
        return cursor == total
    }

    private fun auto(segments: List<Segment>, minutes: Int): List<Chapter> {
        val targetMs = minutes.coerceIn(1, 60) * 60_000L
        val out = mutableListOf<Chapter>()
        var start = 0
        for (i in 1 until segments.size) {
            val duration = (segments[i - 1].endMs - segments[start].startMs).coerceAtLeast(0L)
            val gap = (segments[i].startMs - segments[i - 1].endMs).coerceAtLeast(0L)
            val atBoundary = gap > 0L || Regex("""[.!?。！？…]""").containsMatchIn(segments[i - 1].en)
            if (duration >= targetMs && atBoundary || duration >= targetMs * 3 / 2) {
                out += Chapter(start, i - 1, "第 ${out.size + 1} 章")
                start = i
            }
        }
        out += Chapter(start, segments.lastIndex, "第 ${out.size + 1} 章")
        return out
    }
}
