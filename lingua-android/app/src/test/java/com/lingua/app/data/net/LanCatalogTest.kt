package com.lingua.app.data.net

import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test

class LanCatalogTest {

    private val client = LanClient()

    @Test
    fun `catalog pointers map to direct OSS courses`() {
        val text = """
            {"schemaVersion":1,"revision":"cat-9","series":[
              {"seriesId":"cbe","title":"Coffee Break English","subtitle":"自动对齐",
               "mediaKind":"audio","episodeCount":98,"subtitleUnits":98,"sizeBytes":678485478,
               "releaseId":"rel-1","rev":"fp-1",
               "entryUrl":"http://192.0.2.2:26631/bucket/courses/cbe/releases/rel-1/entry.json",
               "unitAliases":{"old":"a","a":"new"}},
              {"seriesId":"legacy","title":"旧条目","episodeCount":2,"subtitleUnits":null,
               "sizeBytes":null,"releaseId":"rel-2","rev":"fp-2",
               "entryUrl":"http://192.0.2.2:26631/bucket/courses/legacy/releases/rel-2/entry.json",
               "unitAliases":{}},
              {"seriesId":"broken","title":"缺少入口","episodeCount":1,"entryUrl":""}
            ]}
        """.trimIndent()
        val index = client.parseCatalog(text)

        assertEquals("cat-9", index.revision)
        assertEquals(2, index.courses.size)
        val cbe = index.courses[0]
        assertEquals("cbe", cbe.id)
        assertEquals("Coffee Break English", cbe.title)
        assertEquals("Coffee Break English", cbe.seriesTitle)
        assertEquals(98, cbe.units)
        assertEquals(98, cbe.subtitleUnits)
        assertEquals(678485478L, cbe.sizeBytes)
        assertEquals("catalog", cbe.kind)
        assertTrue(cbe.isCatalog)
        assertFalse(cbe.isZip)
        assertEquals(
            "http://192.0.2.2:26631/bucket/courses/cbe/releases/rel-1/entry.json",
            cbe.path
        )
        assertEquals("fp-1", cbe.rev)
        assertEquals("audio", cbe.mediaKind)
        assertEquals(mapOf("old" to "new", "a" to "new"), cbe.unitAliases)

        val legacy = index.courses[1]
        assertEquals(0, legacy.subtitleUnits)
        assertEquals(0L, legacy.sizeBytes)
        assertTrue(legacy.unitAliases.isEmpty())
    }

    @Test
    fun `empty catalog series yields an empty index instead of failing`() {
        val index = client.parseCatalog("""{"schemaVersion":1,"revision":"r","series":[]}""")
        assertEquals("r", index.revision)
        assertTrue(index.courses.isEmpty())
    }

    @Test
    fun `legacy index parsing still supports courses and albums`() {
        val method = LanClient::class.java
            .getDeclaredMethod("parseIndex", String::class.java)
            .apply { isAccessible = true }
        val legacy = method.invoke(
            client,
            """{"name":"LAN","courses":[{"id":"s1","path":"api/v1/course/s1.json","units":2,"rev":"r1"}]}"""
        ) as LanIndex
        assertEquals("s1", legacy.courses.single().id)
        assertEquals("json", legacy.courses.single().kind)
        assertFalse(legacy.courses.single().isCatalog)
    }
}
