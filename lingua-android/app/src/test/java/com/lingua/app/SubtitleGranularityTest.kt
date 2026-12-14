package com.lingua.app

import com.lingua.app.data.course.Chapter
import com.lingua.app.data.store.Settings
import com.lingua.app.ui.screens.subtitleTimeLabel
import com.lingua.app.ui.screens.transcriptRows
import org.junit.Assert.assertEquals
import org.junit.Assert.assertTrue
import org.junit.Test

class SubtitleGranularityTest {
    @Test
    fun `subtitle granularity defaults to sentences`() {
        assertEquals("sentence", Settings().subGranularity)
    }

    @Test
    fun `stored subtitle granularity accepts only known display modes`() {
        assertEquals("chapter", Settings.normalizeGranularity("chapter"))
        assertEquals("sentence", Settings.normalizeGranularity("sentence"))
        assertEquals("sentence", Settings.normalizeGranularity("invalid"))
        assertEquals("sentence", Settings.normalizeGranularity(null))
    }

    @Test
    fun `chapter transcript groups every sentence under stable indexes`() {
        val chapters = listOf(Chapter(0, 2, "开场"), Chapter(3, 3, "结尾"))
        val rows = transcriptRows(4, chapters, "chapter")

        assertEquals(listOf(-1, 0, 1, 2, -1, 3), rows.map { it.sentenceIndex })
        assertEquals(listOf(true, false, false, false, true, false), rows.map { it.startsChapter })
        assertEquals(listOf(chapters[0], chapters[0], chapters[0], chapters[0], chapters[1], chapters[1]),
            rows.map { it.chapter })
    }

    @Test
    fun `sentence transcript and missing chapters keep the canonical rows`() {
        val chapters = listOf(Chapter(0, 1, "开场"), Chapter(2, 3, "结尾"))
        assertEquals((0..3).toList(), transcriptRows(4, chapters, "sentence").map { it.sentenceIndex })
        assertEquals((0..3).toList(), transcriptRows(4, emptyList(), "chapter").map { it.sentenceIndex })
        assertTrue(transcriptRows(4, chapters, "sentence").none { it.startsChapter })
    }

    @Test
    fun `precise subtitle time is opt-in`() {
        assertEquals(false, Settings().preciseSubtitleTime)
    }

    @Test
    fun `precise subtitle time shows start and end in milliseconds`() {
        assertEquals("04:40.140", subtitleTimeLabel(280_140L, 290_760L, false))
        assertEquals("04:40.140 → 04:50.760", subtitleTimeLabel(280_140L, 290_760L, true))
        assertEquals("00:00.000 → 00:00.005", subtitleTimeLabel(-5L, 5L, true))
    }
}
