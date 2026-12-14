package com.lingua.app

import com.lingua.app.data.course.Chapter
import com.lingua.app.data.course.ChapterRange
import com.lingua.app.data.course.Chaptering
import com.lingua.app.data.course.Segmentation
import com.lingua.app.data.course.Segment
import org.junit.Assert.assertEquals
import org.junit.Test

class ChapteringTest {
    private val segments = listOf(
        Segment(0, 0L, 1_000L, "One.", ""),
        Segment(1, 1_000L, 2_000L, "Two.", ""),
        Segment(2, 2_000L, 3_000L, "Three.", ""),
        Segment(3, 3_000L, 4_000L, "Four.", "")
    )

    @Test
    fun `explicit chapters keep labels and cover every sentence`() {
        val config = Segmentation(
            chapters = listOf(ChapterRange(0, 2, "开场"), ChapterRange(2, 4, "主体"))
        )
        assertEquals(
            listOf(Chapter(0, 1, "开场"), Chapter(2, 3, "主体")),
            Chaptering.build(segments, config)
        )
    }

    @Test
    fun `chapters fall back to target minutes when no labels exist`() {
        val long = (0..5).map { i ->
            Segment(i, i * 60_000L, (i + 1) * 60_000L, "Sentence $i.", "")
        }
        assertEquals(
            listOf(Chapter(0, 1, "第 1 章"), Chapter(2, 3, "第 2 章"), Chapter(4, 5, "第 3 章")),
            Chaptering.build(long, Segmentation(chapterMinutes = 2))
        )
    }
}
