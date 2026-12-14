package com.lingua.app

import com.lingua.app.data.course.CourseEntry
import com.lingua.app.data.net.LanClient
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test

class LanIndexTest {

    @Test
    fun `hub index keeps per-series revision for update checks`() {
        val json = """
            {"name":"Lingua 资源中心","revision":"lib-1","courses":[
              {"id":"s1","title":"系列一","path":"api/v1/course/s1.json",
               "kind":"json","units":3,"size":123,"rev":"rev-1",
               "mediaKind":"mixed","seriesTitle":"系列一"}
            ]}
        """.trimIndent()
        val method = LanClient::class.java
            .getDeclaredMethod("parseIndex", String::class.java)
            .apply { isAccessible = true }
        val index = method.invoke(LanClient(), json) as com.lingua.app.data.net.LanIndex
        assertEquals("lib-1", index.revision)
        assertEquals("rev-1", index.courses.first().rev)
        assertEquals("mixed", index.courses.first().mediaKind)
        assertEquals("系列一", index.courses.first().seriesTitle)

        val entry = CourseEntry(
            "s1", "系列一", 3, false, null,
            remoteRev = "rev-1", latestRev = "rev-2"
        )
        assertTrue(entry.hasUpdate)
        assertFalse(entry.copy(latestRev = "rev-1").hasUpdate)
        assertFalse(entry.copy(remoteRev = "").hasUpdate)
    }
}
