package com.lingua.app

import com.lingua.app.data.course.LrcParser
import org.junit.Assert.assertEquals
import org.junit.Assert.assertTrue
import org.junit.Test

class LrcParserTest {

    private val sample = """
        [al:新概念英语第一册]
        [ti:Excuse Me]
        [00:00.61]Lesson 1 | 第1课
        [00:02.71]Excuse me! | 打扰一下！
        [00:05.61]Listen to the tape. | 听录音。
        [00:29.49]Thank you very much. | 非常感谢。
    """.trimIndent()

    @Test
    fun `parses bilingual lines and skips metadata`() {
        val segments = LrcParser.parse(sample)
        assertEquals(4, segments.size)
        assertEquals("Lesson 1", segments[0].en)
        assertEquals("第1课", segments[0].zh)
        assertEquals("Excuse me!", segments[1].en)
        assertEquals("打扰一下！", segments[1].zh)
        assertEquals("Thank you very much.", segments[3].en)
    }

    @Test
    fun `timestamps and sentence boundaries`() {
        val segments = LrcParser.parse(sample)
        assertEquals(610L, segments[0].startMs)
        assertEquals(2710L, segments[1].startMs)
        assertEquals(5610L, segments[2].startMs)
        assertEquals(5590L, segments[1].endMs)
        assertTrue(segments[3].endMs > segments[3].startMs)
    }

    @Test
    fun `media duration replaces only the fallback last sentence end`() {
        val parsed = LrcParser.parse("[00:01.00]One | 一\n[00:02.00]Two | 二")
        val fitted = LrcParser.fitMediaDuration(parsed, 8000L)

        assertEquals(1980L, fitted[0].endMs)
        assertEquals(8000L, fitted[1].endMs)
        assertEquals(6000L, parsed[1].endMs)
    }

    @Test
    fun `multiple timestamps on one line expand into stable sentences`() {
        val segments = LrcParser.parse("[00:03.00][00:01.00]Repeat | 重复")

        assertEquals(listOf(1_000L, 3_000L), segments.map { it.startMs })
        assertEquals(listOf("Repeat", "Repeat"), segments.map { it.en })
        assertEquals(listOf("重复", "重复"), segments.map { it.zh })
        assertEquals(listOf(0, 1), segments.map { it.index })
        assertEquals(2_980L, segments[0].endMs)
    }

    @Test
    fun `duplicate timestamps drop zero length sentences without remapping survivors`() {
        val segments = LrcParser.parse(
            "[00:01.00]First | 第一\n[00:01.00]Second | 第二\n[00:02.00]Third | 第三"
        )

        assertEquals(listOf("Second", "Third"), segments.map { it.en })
        assertEquals(listOf(0, 1), segments.map { it.index })
        assertEquals(listOf(1_000L, 2_000L), segments.map { it.startMs })
        assertEquals(1_980L, segments[0].endMs)
    }

    @Test
    fun `one digit seconds match the canonical LRC grammar`() {
        val segments = LrcParser.parse("[01:2.5]Short timestamp | 短时间")

        assertEquals(62_500L, segments.single().startMs)
    }

    @Test
    fun `duration is used for the last sentence`() {
        val segments = LrcParser.parse(sample, 40_000L)
        assertEquals(40_000L, segments.last().endMs)
    }

    @Test
    fun `binary search finds current sentence`() {
        val segments = LrcParser.parse(sample)
        assertEquals(0, LrcParser.segmentAt(segments, 0L))
        assertEquals(1, LrcParser.segmentAt(segments, 3_000L))
        assertEquals(2, LrcParser.segmentAt(segments, 10_000L))
        assertEquals(3, LrcParser.segmentAt(segments, 35_000L))
    }

    @Test
    fun `shift moves the whole timeline`() {
        val segments = LrcParser.parse(sample, 40_000L)
        val later = LrcParser.shift(segments, 500L)
        assertEquals(1_110L, later[0].startMs)
        assertEquals(3_210L, later[1].startMs)
        assertEquals(40_500L, later.last().endMs)
        // 字幕延后 0.5s：3.0s 时仍停在第一句，3.3s 才切到第二句
        assertEquals(0, LrcParser.segmentAt(later, 3_000L))
        assertEquals(1, LrcParser.segmentAt(later, 3_300L))

        val earlier = LrcParser.shift(segments, -500L)
        assertEquals(110L, earlier[0].startMs)
        assertEquals(2_210L, earlier[1].startMs)
    }

    @Test
    fun `shift never pushes timestamps below zero`() {
        val segments = LrcParser.shift(LrcParser.parse(sample), -1_000L)
        assertEquals(0L, segments[0].startMs)
        assertTrue(segments[0].endMs > segments[0].startMs)
        assertTrue(segments.zipWithNext().all { (a, b) -> b.startMs >= a.startMs })
    }

    @Test
    fun `empty text is tolerated`() {
        assertTrue(LrcParser.parse("[ti:Nothing]").isEmpty())
        assertTrue(LrcParser.parse("").isEmpty())
    }
}
