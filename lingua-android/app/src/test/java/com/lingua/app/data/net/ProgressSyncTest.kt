package com.lingua.app.data.net

import com.lingua.app.data.store.StoreState
import org.json.JSONObject
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

/**
 * 跨端进度字段对齐（v0.2.1 P0）：
 * 手机只发 seg + posAt、服务端又拿 posMs 覆盖，会让网页记下的秒级位置归零；
 * 手机只读 last、不读 units，会让网页听过的位置在手机上失效。
 */
class ProgressSyncTest {

    private fun state(
        lastPosMs: Long,
        lastAt: Long = 1_700_000_000_000L
    ) = StoreState(
        lastCourseId = "nce1",
        lastUnitId = "u006",
        lastSeg = 3,
        lastAt = lastAt,
        lastPosMs = lastPosMs,
        completed = setOf("nce1|u001"),
        completedAt = mapOf("nce1|u001" to 100L)
    )

    @Test
    fun `doc carries posMs for the playing unit and last`() {
        val doc = ProgressSync.buildDoc(state(lastPosMs = 5754L), "android-1")

        val unit = doc.getJSONObject("units").getJSONObject("nce1|u006")
        assertEquals(5754L, unit.getLong("posMs"))
        assertEquals(3, unit.getInt("seg"))
        assertEquals(1_700_000_000_000L, unit.getLong("posAt"))

        val last = doc.getJSONObject("last")
        assertEquals(5754L, last.getLong("posMs"))
        assertEquals(3, last.getInt("seg"))
        assertEquals("u006", last.getString("unitId"))
    }

    @Test
    fun `legacy state without posMs omits the field instead of sending zero`() {
        // 旧版状态文件升级上来时毫秒位置未知（-1）：发 0 会把服务端记下的位置抹掉
        val doc = ProgressSync.buildDoc(state(lastPosMs = -1L), "android-1")

        val unit = doc.getJSONObject("units").getJSONObject("nce1|u006")
        assertFalse(unit.has("posMs"))
        assertEquals(3, unit.getInt("seg"))
        assertFalse(doc.getJSONObject("last").has("posMs"))
    }

    @Test
    fun `explicit zero position is still reported`() {
        // 播完整课后锚点归零是一次真实上报，必须带 posMs = 0
        val doc = ProgressSync.buildDoc(state(lastPosMs = 0L), "android-1")
        val unit = doc.getJSONObject("units").getJSONObject("nce1|u006")
        assertTrue(unit.has("posMs"))
        assertEquals(0L, unit.getLong("posMs"))
    }

    @Test
    fun `newest position prefers the unit with the latest posAt`() {
        val doc = JSONObject()
            .put("units", JSONObject()
                .put("nce1|u006", JSONObject().put("seg", 2).put("posMs", 3000).put("posAt", 100L))
                .put("nce1|u007", JSONObject().put("seg", 5).put("posMs", 6120).put("posAt", 300L)))
            .put("last", JSONObject()
                .put("courseId", "nce1").put("unitId", "u006")
                .put("seg", 2).put("posMs", 3000).put("at", 150L))

        val pos = newestPosition(doc)!!
        assertEquals("u007", pos.unitId)
        assertEquals(5, pos.seg)
        assertEquals(6120L, pos.posMs)
        assertEquals(300L, pos.at)
    }

    @Test
    fun `last wins when it is newer than every unit`() {
        val doc = JSONObject()
            .put("units", JSONObject()
                .put("nce1|u006", JSONObject().put("seg", 2).put("posMs", 3000).put("posAt", 100L)))
            .put("last", JSONObject()
                .put("courseId", "nce2").put("unitId", "u001")
                .put("seg", 1).put("posMs", 900).put("at", 400L))

        val pos = newestPosition(doc)!!
        assertEquals("nce2", pos.courseId)
        assertEquals("u001", pos.unitId)
        assertEquals(900L, pos.posMs)
    }

    @Test
    fun `done only units never become a resume anchor`() {
        val doc = JSONObject()
            .put("units", JSONObject()
                .put("nce1|u001", JSONObject().put("done", true).put("doneAt", 50L)))
        assertNull(newestPosition(doc))
    }

    @Test
    fun `missing posMs is reported as unknown instead of zero`() {
        // Android v0.2.0 上传的载荷：只有 seg + posAt
        val doc = JSONObject()
            .put("units", JSONObject()
                .put("nce1|u006", JSONObject().put("seg", 4).put("posAt", 200L)))
        val pos = newestPosition(doc)!!
        assertEquals(4, pos.seg)
        assertNull(pos.posMs)
    }

    @Test
    fun `tombstone beats an older local favorite so deletion propagates`() {
        // 服务端在 200 删除，本地副本最后操作在 100：删除必须生效，不能并回本地旧项
        assertFalse(keptAfterTombstone(tombAt = 200L, localAt = 100L))
        // 本地没有墓碑记录（旧副本）：同样让服务端删除生效
        assertFalse(keptAfterTombstone(tombAt = 200L, localAt = 0L))
    }

    @Test
    fun `local item re-added after deletion wins over the tombstone`() {
        // 删后又重新加回：本地操作时间晚于墓碑，允许并回
        assertTrue(keptAfterTombstone(tombAt = 200L, localAt = 300L))
    }

    @Test
    fun `no tombstone keeps locally added items`() {
        // 服务端没有墓碑（本地新增 / 服务端无记录）：无条件并回
        assertTrue(keptAfterTombstone(tombAt = 0L, localAt = 0L))
        assertTrue(keptAfterTombstone(tombAt = 0L, localAt = 500L))
    }
}
