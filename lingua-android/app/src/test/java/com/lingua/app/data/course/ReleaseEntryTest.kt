package com.lingua.app.data.course

import org.json.JSONException
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test

class ReleaseEntryTest {

    private val entryJson = """
        {"schemaVersion":3,"id":"s1","seriesId":"s1","seriesTitle":"系列一","title":"系列一",
         "subtitle":"副标题","level":"B1","mediaKind":"audio","releaseId":"rel1","rev":"fp1",
         "unitAliases":{"old":"u1"},
         "units":[
           {"id":"u1","index":1,"title":"第一课","duration":12.5,"entry":"http://oss.test/courses/s1/releases/rel1/units/u1.json"},
           {"id":"u2","index":2,"title":"第二课","duration":9.0,"entry":"http://oss.test/courses/s1/releases/rel1/units/u2.json"}
         ]}
    """.trimIndent()

    @Test
    fun `lazy release entry is detected`() {
        val o = org.json.JSONObject(entryJson)
        assertTrue(ReleaseEntry.isLazyEntry(o))
        assertFalse(ReleaseEntry.isLazyEntry(org.json.JSONObject("""{"id":"x","units":[{"id":"u1","audio":[{"url":"http://a/b.m4a"}]}]}""")))
        assertFalse(ReleaseEntry.isLazyEntry(org.json.JSONObject("""{"id":"x","units":[]}""")))
    }

    @Test
    fun `hydrate fetches every unit and keeps entry metadata`() {
        val requested = mutableListOf<String>()
        val full = ReleaseEntry.hydrateText(entryJson) { url ->
            requested += url
            if (url.endsWith("u1.json")) {
                """{"id":"u1","audio":[{"variant":"main","label":"原声","url":"http://oss.test/assets/a.m4a",
                    "lrc":"http://oss.test/assets/a.lrc","subtitles":[{"id":"main","file":"http://oss.test/assets/a.lrc"}]}],
                    "contentRef":"http://oss.test/assets/a.json"}"""
            } else {
                """{"id":"u2","title":"更新后的标题","audio":[{"variant":"main","url":"http://oss.test/assets/b.m4a"}],
                    "contentRef":"http://oss.test/assets/b.json"}"""
            }
        }
        assertEquals(2, requested.size)
        assertTrue(requested[0].endsWith("units/u1.json"))

        val pkg = CourseParser.parse(full)
        assertEquals("s1", pkg.id)
        assertEquals("系列一", pkg.title)
        assertEquals("s1", pkg.seriesId)
        assertEquals("audio", pkg.mediaKind)
        assertEquals(mapOf("old" to "u1"), pkg.unitAliases)
        assertEquals(2, pkg.units.size)
        val u1 = pkg.units[0]
        assertEquals("u1", u1.id)
        assertEquals("第一课", u1.title) // 单元 JSON 没带 title 时用摘要兜底
        assertEquals(12.5, u1.duration, 0.0001)
        assertEquals(1, u1.audio.size)
        assertEquals("http://oss.test/assets/a.m4a", u1.audio[0].url)
        assertEquals("http://oss.test/assets/a.lrc", u1.audio[0].lrc)
        assertEquals("http://oss.test/assets/a.json", u1.contentRef)
        val u2 = pkg.units[1]
        assertEquals("更新后的标题", u2.title) // 单元 JSON 的字段覆盖摘要
        assertEquals("http://oss.test/assets/b.m4a", u2.audio[0].url)
    }

    @Test
    fun `hydrate refuses incomplete units instead of writing half a course`() {
        var calls = 0
        try {
            ReleaseEntry.hydrateText(entryJson) { url ->
                calls++
                if (url.endsWith("u1.json")) """{"id":"u1","audio":[{"url":"http://oss.test/a.m4a"}]}"""
                else """{"id":"u2"}"""
            }
            throw AssertionError("should fail when a unit has no audio")
        } catch (e: IllegalStateException) {
            assertTrue(e.message.orEmpty().contains("u2"))
        }
        assertEquals(2, calls)

        // 网络异常直接向上抛，由调用方报错
        try {
            ReleaseEntry.hydrateText(entryJson) { throw IllegalStateException("HTTP 404") }
            throw AssertionError("should propagate fetch failure")
        } catch (e: IllegalStateException) {
            assertEquals("HTTP 404", e.message)
        }
    }

    @Test
    fun `invalid entry json fails with a clear error`() {
        try {
            ReleaseEntry.hydrateText("""{"id":"s1"}""") { "" }
            throw AssertionError("should fail")
        } catch (e: IllegalStateException) {
            assertTrue(e.message.orEmpty().contains("units"))
        }
        try {
            ReleaseEntry.hydrateText("not json") { "" }
            throw AssertionError("should fail")
        } catch (e: JSONException) {
            // JSON 解析异常按原样抛出，调用方统一包装成导入失败
            assertTrue(true)
        }
    }
}
