package com.lingua.app.data.store

import java.time.LocalDate
import org.json.JSONArray
import org.json.JSONObject
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test

class UnitAliasesTest {

    private val aliases = mapOf(
        "s1" to mapOf("a" to "b", "b" to "c"),
        "old-only" to mapOf("u1" to "u2")
    )

    @Test
    fun `normalize resolves chains and drops self mappings`() {
        val n = UnitAliases.normalize(
            mapOf(
                "a" to "b", "b" to "c",
                "self" to "self",
                "x" to "y", "y" to "x"
            )
        )
        assertEquals("c", n["a"])
        assertEquals("c", n["b"])
        assertFalse(n.containsKey("self"))
        // 环不崩溃，仍保留映射
        assertEquals("y", n["x"])
    }

    @Test
    fun `state keys are migrated and collisions merged like the server`() {
        val st = StoreState(
            lastCourseId = "s1",
            lastUnitId = "a",
            completed = setOf("s1|a", "s1|b", "s2|a"),
            completedAt = mapOf("s1|a" to 500L, "s1|b" to 100L, "s2|a" to 70L),
            favorites = listOf(Ref("a", 1, "s1"), Ref("b", 1, "s1")),
            playlists = listOf(
                Playlist("p1", "P", listOf(Ref("a", 2, "s1"), Ref("b", 3, "s1")))
            ),
            marks = mapOf(
                "fav|s1|a|1" to 10L,
                "fav|s1|b|1" to 20L,
                "plref|p1|s1|a|2" to 30L,
                "plref|p1|s1|b|2" to 40L,
                "pl|p1" to 5L,
                "goal" to 7L
            ),
            playlistProgress = mapOf(
                "pl:p1" to mapOf("s1|a" to 3, "s1|b" to 5, "s2|a" to 2)
            ),
            playlistLastRef = mapOf("pl:p1" to "s1|a"),
            history = listOf(
                HistoryEntry("s1", "a", 100L),
                HistoryEntry("s1", "b", 300L),
                HistoryEntry("s2", "a", 50L)
            ),
            recentHidden = setOf("s1|a", "s2|a"),
            queueRefs = listOf(Ref("a", -1, "s1"), Ref("b", 4, "s1")),
            plan = Plan(
                startDate = LocalDate.of(2026, 1, 1).toString(),
                units = listOf("s1|a", "s1|b", "s2|a"),
                removed = setOf("s1|a"),
                done = mapOf("s1|a|0" to 500L, "s1|b|0" to 200L),
                skipped = mapOf(
                    "s1|a|1" to Skipped(100L, true),
                    "s1|b|1" to Skipped(200L, false)
                ),
                todayTaskKeys = listOf("s1|a|0")
            )
        )

        val out = UnitAliases.applyToState(st, aliases)

        assertEquals(setOf("s1|c", "s2|a"), out.completed)
        assertEquals(100L, out.completedAt["s1|c"])
        assertEquals(70L, out.completedAt["s2|a"])
        assertEquals("c", out.lastUnitId)
        assertEquals("s1", out.lastCourseId)
        // 两个收藏条目合并到同一新 id + 同句，去重
        assertEquals(listOf(Ref("c", 1, "s1")), out.favorites)
        assertEquals(
            listOf(Ref("c", -1, "s1"), Ref("c", 4, "s1")),
            out.queueRefs
        )
        assertEquals(
            listOf(Ref("c", 2, "s1"), Ref("c", 3, "s1")),
            out.playlists.single().refs
        )
        assertEquals(20L, out.marks["fav|s1|c|1"])
        assertEquals(40L, out.marks["plref|p1|s1|c|2"])
        assertEquals(5L, out.marks["pl|p1"])
        assertEquals(7L, out.marks["goal"])
        assertEquals(5, out.playlistProgress["pl:p1"]?.get("s1|c"))
        assertEquals(2, out.playlistProgress["pl:p1"]?.get("s2|a"))
        assertEquals("s1|c", out.playlistLastRef["pl:p1"])
        assertEquals(
            listOf(HistoryEntry("s1", "c", 300L), HistoryEntry("s2", "a", 50L)),
            out.history
        )
        assertEquals(setOf("s1|c", "s2|a"), out.recentHidden)

        val plan = out.plan!!
        assertEquals(listOf("s1|c", "s2|a"), plan.units)
        assertEquals(setOf("s1|c"), plan.removed)
        assertEquals(200L, plan.done["s1|c|0"])
        assertEquals(Skipped(200L, false), plan.skipped["s1|c|1"])
        assertEquals(listOf("s1|c|0"), plan.todayTaskKeys)

        // 幂等
        assertEquals(out, UnitAliases.applyToState(out, aliases))
    }

    @Test
    fun `progress doc keys are renamed and merged`() {
        val doc = JSONObject()
            .put(
                "units",
                JSONObject()
                    .put(
                        "s1|a",
                        JSONObject().put("done", true).put("doneAt", 500L)
                            .put("seg", 1).put("posAt", 100L).put("posMs", 10L)
                    )
                    .put(
                        "s1|b",
                        JSONObject().put("doneAt", 300L)
                            .put("seg", 4).put("posAt", 200L).put("posMs", 4000L)
                    )
                    .put("s2|a", JSONObject().put("seg", 2).put("posAt", 10L))
            )
            .put(
                "last",
                JSONObject().put("courseId", "s1").put("unitId", "a")
                    .put("seg", 1).put("posAt", 100L)
            )
            .put(
                "favorites",
                JSONObject()
                    .put("s1|a|1", JSONObject().put("at", 10L))
                    .put("s1|b|1", JSONObject().put("at", 20L))
            )
            .put(
                "playlists",
                JSONObject().put(
                    "p1",
                    JSONObject().put(
                        "refs",
                        JSONObject()
                            .put("s1|a|1", JSONObject().put("at", 10L))
                            .put("s1|b|1", JSONObject().put("at", 20L))
                    )
                )
            )
            .put(
                "plan",
                JSONObject()
                    .put("units", JSONArray().put("s1|a").put("s1|b").put("s2|a"))
                    .put("removed", JSONArray().put("s1|a"))
                    .put("done", JSONObject().put("s1|a|0", 100L).put("s1|b|0", 50L))
                    .put(
                        "skipped",
                        JSONObject()
                            .put("s1|a|1", JSONObject().put("at", 10L).put("on", false))
                            .put("s1|b|1", JSONObject().put("at", 30L).put("on", true))
                    )
            )

        val out = UnitAliases.applyToDoc(doc, aliases)

        val units = out.getJSONObject("units")
        assertFalse(units.has("s1|a"))
        assertFalse(units.has("s1|b"))
        val merged = units.getJSONObject("s1|c")
        assertTrue(merged.getBoolean("done"))
        assertEquals(300L, merged.getLong("doneAt"))
        assertEquals(4, merged.getInt("seg"))
        assertEquals(200L, merged.getLong("posAt"))
        assertEquals(4000L, merged.getLong("posMs"))
        assertEquals(2, units.getJSONObject("s2|a").getInt("seg"))

        assertEquals("c", out.getJSONObject("last").getString("unitId"))
        assertTrue(out.getJSONObject("favorites").has("s1|c|1"))
        assertEquals(
            20L,
            out.getJSONObject("favorites").getJSONObject("s1|c|1").getLong("at")
        )
        val refs = out.getJSONObject("playlists").getJSONObject("p1").getJSONObject("refs")
        assertTrue(refs.has("s1|c|1"))
        assertEquals(20L, refs.getJSONObject("s1|c|1").getLong("at"))

        val plan = out.getJSONObject("plan")
        assertEquals(2, plan.getJSONArray("units").length())
        assertEquals("s1|c", plan.getJSONArray("units").getString(0))
        assertEquals("s2|a", plan.getJSONArray("units").getString(1))
        assertEquals(1, plan.getJSONArray("removed").length())
        assertEquals("s1|c", plan.getJSONArray("removed").getString(0))
        assertEquals(50L, plan.getJSONObject("done").getLong("s1|c|0"))
        val skipped = plan.getJSONObject("skipped").getJSONObject("s1|c|1")
        assertEquals(30L, skipped.getLong("at"))
        assertTrue(skipped.getBoolean("on"))

        // 原始文档不被修改
        assertTrue(doc.getJSONObject("units").has("s1|a"))
    }

    @Test
    fun `fromJson and toJson round trip normalized aliases`() {
        val o = JSONObject()
            .put("a", "b")
            .put("b", "c")
            .put("self", "self")
        val parsed = UnitAliases.fromJson(o)
        assertEquals("c", parsed["a"])
        assertEquals("c", parsed["b"])
        assertEquals(parsed, UnitAliases.fromJson(UnitAliases.toJson(parsed)))
    }
}
