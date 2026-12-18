package com.lingua.app

import com.lingua.app.data.store.SubtitleOffset
import org.junit.Assert.assertEquals
import org.junit.Test

class SubtitleOffsetTest {

    @Test
    fun `step is fifty milliseconds`() {
        assertEquals(50, SubtitleOffset.STEP_MS)
    }

    @Test
    fun `clamp snaps to fifty millisecond steps and limits range`() {
        assertEquals(150, SubtitleOffset.clamp(170))
        assertEquals(-50, SubtitleOffset.clamp(-60))
        assertEquals(0, SubtitleOffset.clamp(20))
        assertEquals(SubtitleOffset.LIMIT_MS, SubtitleOffset.clamp(999_999))
        assertEquals(-SubtitleOffset.LIMIT_MS, SubtitleOffset.clamp(-999_999))
    }

    @Test
    fun `format keeps two decimals with sign`() {
        assertEquals("0.00 s", SubtitleOffset.fmt(0))
        assertEquals("+0.15 s", SubtitleOffset.fmt(150))
        assertEquals("-0.05 s", SubtitleOffset.fmt(-50))
    }
}
