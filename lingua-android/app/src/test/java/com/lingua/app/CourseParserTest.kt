package com.lingua.app

import com.lingua.app.data.course.CourseParser
import com.lingua.app.data.course.SegRange
import org.junit.Assert.assertEquals
import org.junit.Assert.assertTrue
import org.junit.Test
import java.io.File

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
    fun `loads the supplied NCE1 package as-is`() {
        val file = File("src/main/assets/data_courses_nce1.json")
        assertTrue("asset missing: ${file.absolutePath}", file.exists())
        val course = CourseParser.parse(file.readText())

        assertEquals(1, course.schemaVersion)
        assertEquals("nce1", course.id)
        assertEquals(72, course.units.size)
        assertEquals(3, course.groups.size)
        assertEquals("Excuse Me", course.units.first().title)
        assertEquals(2, course.units.first().audio.size)
        assertTrue(course.units.all { it.audio.isNotEmpty() })
        assertTrue(course.units.all { it.audio.first().url.startsWith("https://") })
        assertTrue(course.units.all { it.audio.first().lrc.isNotBlank() })
        assertTrue(course.units.all { it.contentRef.isNotBlank() })
        assertTrue(course.license.isNotBlank())
        assertTrue(course.audioNote.contains("外链"))
    }

    @Test
    fun `built-in Coffee Break English sample uses absolute episode links`() {
        val file = File("src/main/assets/coffeebreakenglish.json")
        assertTrue("sample missing: ${file.absolutePath}", file.exists())
        val course = CourseParser.parse(file.readText())
        assertEquals("cbe", course.id)
        assertEquals(50, course.units.size)
        assertTrue(course.units.all { it.audio.isNotEmpty() })
        assertTrue(course.units.all { it.audio.first().url.startsWith("https://") })
        assertTrue(course.units.all { it.contentRef.isNotBlank() })
    }

    @Test
    fun `external Coffee Break English package declares no timeline tracks`() {
        val file = File("src/main/assets/coffeebreakenglish.json")
        assertTrue("sample missing: ${file.absolutePath}", file.exists())
        val course = CourseParser.parse(file.readText())
        // 官方播客没有字幕轨：外链版只能整课播放，逐句链路要靠自备 LRC 补齐
        assertEquals(0, course.units.flatMap { it.audio }.count { it.lrc.isNotBlank() })
        assertTrue(course.license.contains("不自托管"))
    }

    @Test
    fun `NCE1 keeps its external LRC timelines`() {
        val course = CourseParser.parse(File("src/main/assets/data_courses_nce1.json").readText())
        assertTrue(course.units.all { unit ->
            unit.audio.all { track -> track.lrc.startsWith("https://") }
        })
    }

    @Test
    fun `offline packages keep their base directory`() {
        val file = File("src/main/assets/data_courses_nce1.json")
        if (!file.exists()) return
        val course = CourseParser.parse(file.readText(), "/data/user/0/com.lingua.app/files/courses/demo")
        assertEquals("/data/user/0/com.lingua.app/files/courses/demo", course.baseDir)
        assertEquals(72, course.units.size)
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

    @Test
    fun `no local audio is embedded in the package`() {
        val file = File("src/main/assets/data_courses_nce1.json")
        if (!file.exists()) return
        val tracks = CourseParser.parse(file.readText()).units.flatMap { it.audio }
        assertEquals(108, tracks.size)
        assertEquals(0, tracks.count { !it.url.startsWith("https://") })
        assertEquals(0, tracks.count { !it.lrc.startsWith("https://") })
    }
}
