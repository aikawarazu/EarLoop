package com.lingua.app

import com.lingua.app.data.course.CourseParser
import com.lingua.app.data.course.SegRange
import org.junit.Assert.assertEquals
import org.junit.Test

class CourseParserTest {

    @Test
    fun `missing saved subtitle pack falls back to the current track's available pack`() {
        val track = com.lingua.app.data.course.AudioTrack(
            variant = "main", label = "Main", url = "a.mp3", lrc = "legacy.lrc",
            subtitles = listOf(
                com.lingua.app.data.course.SubtitlePack("explained", "讲解", "", "", "explained.lrc"),
                com.lingua.app.data.course.SubtitlePack("bilingual", "英中", "", "", "bilingual.lrc")
            )
        )

        assertEquals("explained", track.selectedPack("removed")!!.id)
        assertEquals("bilingual", track.selectedPack("bilingual")!!.id)
    }

    @Test
    fun `offline packages keep their base directory`() {
        val pkg = CourseParser.parse(
            """{"schemaVersion":1,"id":"demo","title":"Demo","units":[
                 {"id":"u1","index":1,"audio":[{"url":"media/001.mp3","lrc":"subtitles/001.lrc"}]},
                 {"id":"u2","index":2,"audio":[{"url":"media/002.mp3"}]}]}""",
            "/data/user/0/com.lingua.app/files/courses/demo"
        )
        assertEquals("/data/user/0/com.lingua.app/files/courses/demo", pkg.baseDir)
        assertEquals(2, pkg.units.size)
    }

    @Test
    fun `relative media resolves against the import base url`() {
        val pkg = CourseParser.parse(
            """{"schemaVersion":1,"id":"lan","title":"LAN 包","units":[
                 {"id":"u1","index":1,"audio":[{"variant":"new","url":"media/001.mp3","lrc":"subtitles/001.lrc"}]}]}""",
            null,
            "http://192.168.1.8:8787/pack"
        )
        assertEquals(
            "http://192.168.1.8:8787/pack/media/001.mp3",
            pkg.absolute("media/001.mp3")
        )
        assertEquals(
            "http://192.168.1.8:8787/pack/subtitles/001.lrc",
            pkg.absolute("subtitles/001.lrc")
        )
        // 绝对外链不被改写
        assertEquals("https://cdn.example.com/a.mp3", pkg.absolute("https://cdn.example.com/a.mp3"))
    }

    @Test
    fun `no base url leaves relative paths untouched`() {
        val pkg = CourseParser.parse(
            """{"id":"x","units":[{"id":"u1","audio":[{"url":"media/a.mp3"}]}]}"""
        )
        assertEquals("media/a.mp3", pkg.absolute("media/a.mp3"))
    }

    @Test
    fun `parses mixed audio video units and external embed`() {
        val pkg = CourseParser.parse(
            """{"schemaVersion":1,"id":"mix","title":"Mix","mediaKind":"mixed","units":[
                 {"id":"u1","index":1,"title":"Lesson 1","mediaKind":"mixed",
                  "audio":[
                    {"variant":"main","url":"media/a.mp3","lrc":"subtitles/a.lrc","kind":"audio"},
                    {"variant":"video","url":"media/v.mp4","kind":"video",
                     "mime":"video/mp4","poster":"media/v.poster.jpg","duration":12.5}
                  ],
                  "video":{"provider":"bilibili","bvid":"BV1xx","page":2,
                           "embed":"https://player.bilibili.com/player.html?bvid=BV1xx"}}
               ]}"""
        )
        assertEquals("mix", pkg.seriesId)
        assertEquals("Mix", pkg.seriesTitle)
        val unit = pkg.units.first()
        assertEquals("mixed", unit.mediaKind)
        assertEquals(2, unit.audio.size)
        assertEquals("video", unit.audio[1].kind)
        assertEquals("mp4", unit.audio[1].extension())
        assertEquals("media/v.poster.jpg", unit.audio[1].poster)
        assertEquals("bilibili", unit.video?.provider)
        assertEquals(2, unit.video?.page)
    }

    @Test
    fun `v2 subtitle packs preserve identity and manual paragraph ranges`() {
        val pkg = CourseParser.parse(
            """{"schemaVersion":2,"id":"v2","units":[{"id":"u1","audio":[{
                 "url":"media/a.mp3","subtitles":[
                   {"id":"main","label":"英中","file":"subtitles/a.lrc","version":3,"sha256":"abc",
                    "segmentation":{"mode":"manual","paragraphs":[{"start":0,"end":2},{"start":2,"end":4}]}}
                 ]}]}]}"""
        )
        val pack = pkg.units.single().audio.single().packs().single()

        assertEquals("main", pack.id)
        assertEquals(3, pack.version)
        assertEquals("abc", pack.sha256)
        assertEquals("explicit", pack.segmentation.resolvedMode())
        assertEquals(listOf(SegRange(0, 2), SegRange(2, 4)), pack.segmentation.ranges)
    }

    @Test
    fun `invalid explicit paragraph items are retained for whole-set validation`() {
        val pkg = CourseParser.parse(
            """{"schemaVersion":2,"id":"v2","units":[{"id":"u1","audio":[{
                 "url":"media/a.mp3","subtitles":[
                   {"id":"main","file":"subtitles/a.lrc",
                    "segmentation":{"mode":"explicit","paragraphs":[
                      {"start":0,"end":1},{"start":1,"end":1.5},{"start":1.5,"end":2}]}}
                 ]}]}]}"""
        )
        val pack = pkg.units.single().audio.single().packs().single()

        assertEquals(listOf(SegRange(0, 1), SegRange(1, -1), SegRange(-1, 2)),
            pack.segmentation.ranges)
    }

    @Test
    fun `missing requested subtitle pack does not borrow another pack segmentation`() {
        val pkg = CourseParser.parse(
            """{"id":"v2","units":[{"id":"u1","audio":[{"url":"media/a.mp3","subtitles":[
                 {"id":"main","file":"subtitles/main.lrc","segmentation":{"mode":"explicit","paragraphs":[{"start":0,"end":2}]}}
                 ]}]}]}"""
        )
        val track = pkg.units.single().audio.single()

        assertEquals(null, track.pack("missing"))
    }
}
