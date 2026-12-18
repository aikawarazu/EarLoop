package com.lingua.app.ui.screens

import org.junit.Assert.assertEquals
import org.junit.Assert.assertNull
import org.junit.Test

class RecentDaysInputTest {

    @Test
    fun `sanitize keeps only ascii digits and caps length at four`() {
        assertEquals("45", RecentDaysInput.sanitize("45"))
        assertEquals("30", RecentDaysInput.sanitize(" 30 天"))
        assertEquals("1234", RecentDaysInput.sanitize("123456"))
        // 全角数字与符号不是合法输入，全部滤掉
        assertEquals("", RecentDaysInput.sanitize("３０"))
        assertEquals("", RecentDaysInput.sanitize("abc-+"))
        assertEquals("7", RecentDaysInput.sanitize("最近 7 天"))
    }

    @Test
    fun `parse accepts only one to three hundred sixty five`() {
        assertEquals(1, RecentDaysInput.parse("1"))
        assertEquals(45, RecentDaysInput.parse("45"))
        assertEquals(365, RecentDaysInput.parse("365"))
        assertEquals(30, RecentDaysInput.parse("030"))
        assertNull(RecentDaysInput.parse(""))
        assertNull(RecentDaysInput.parse("0"))
        assertNull(RecentDaysInput.parse("366"))
        assertNull(RecentDaysInput.parse("2024"))
        assertNull(RecentDaysInput.parse("abc"))
        assertNull(RecentDaysInput.parse("-1"))
    }

    @Test
    fun `error explains out of range input and stays quiet while empty`() {
        assertNull(RecentDaysInput.error(""))
        assertNull(RecentDaysInput.error("1"))
        assertNull(RecentDaysInput.error("365"))
        assertEquals("最少 1 天", RecentDaysInput.error("0"))
        assertEquals("最少 1 天", RecentDaysInput.error("000"))
        assertEquals("最多 365 天", RecentDaysInput.error("366"))
        assertEquals("最多 365 天", RecentDaysInput.error("2024"))
        assertEquals("请输入数字", RecentDaysInput.error("abc"))
    }

    @Test
    fun `step clamps at both boundaries and recovers from invalid text with fallback`() {
        assertEquals("11", RecentDaysInput.step("10", 1, 7))
        assertEquals("9", RecentDaysInput.step("10", -1, 7))
        assertEquals("1", RecentDaysInput.step("1", -1, 7))
        assertEquals("365", RecentDaysInput.step("365", 1, 7))
        // 无效输入用 fallback + delta 恢复，且 fallback 也会先夹到合法范围
        assertEquals("8", RecentDaysInput.step("", 1, 7))
        assertEquals("6", RecentDaysInput.step("999", -1, 7))
        assertEquals("2", RecentDaysInput.step("abc", 1, 0))
        assertEquals("365", RecentDaysInput.step("abc", 1, 999))
    }

    @Test
    fun `presets are sorted and inside the allowed range`() {
        assertEquals(listOf(3, 7, 10, 30, 90), RECENT_CUSTOM_PRESETS)
        for (preset in RECENT_CUSTOM_PRESETS) {
            assertEquals(preset, RecentDaysInput.parse(preset.toString()))
            assertNull(RecentDaysInput.error(preset.toString()))
        }
    }
}
