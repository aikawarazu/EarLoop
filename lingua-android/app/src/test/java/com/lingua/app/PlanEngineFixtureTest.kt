package com.lingua.app

import com.lingua.app.data.plan.PlanDay
import com.lingua.app.data.plan.PlanEngine
import com.lingua.app.data.plan.PlanTask
import com.lingua.app.data.store.Plan
import com.lingua.app.data.store.Skipped
import org.json.JSONArray
import org.json.JSONObject
import org.junit.Assert.assertEquals
import org.junit.Assert.assertTrue
import org.junit.Test
import java.time.LocalDate
import java.time.ZoneId

/**
 * 与网页端 `lingua-web/js/plan.js` 共用同一份夹具：
 * `lingua-android/app/src/test/resources/plan-fixtures.json`（网页侧跑 `node lingua-web/tests/plan.test.js`）。
 * 夹具里的期望值是按算法手工推导的，所以任何一端改了算法，这里或网页测试都会红。
 */
class PlanEngineFixtureTest {

    private val fixture: JSONObject by lazy {
        val stream = javaClass.classLoader!!.getResourceAsStream("plan-fixtures.json")
        assertTrue("找不到 plan-fixtures.json", stream != null)
        JSONObject(stream!!.bufferedReader().use { it.readText() })
    }

    private fun localNoonMillis(text: String): Long =
        LocalDate.parse(text).atTime(12, 0).atZone(ZoneId.systemDefault()).toInstant().toEpochMilli()

    private fun strings(a: JSONArray?): List<String> =
        if (a == null) emptyList() else (0 until a.length()).map { a.getString(it) }

    private fun planOf(o: JSONObject): Plan {
        val skipped = mutableMapOf<String, Skipped>()
        o.optJSONObject("skipped")?.let { s ->
            s.keys().forEach { key ->
                val e = s.optJSONObject(key) ?: return@forEach
                val at = if (e.has("atDate")) localNoonMillis(e.getString("atDate")) else e.optLong("at", 0L)
                skipped[key] = Skipped(at, e.optBoolean("on", true))
            }
        }
        val done = mutableMapOf<String, Long>()
        o.optJSONObject("done")?.let { d -> d.keys().forEach { done[it] = d.getLong(it) } }
        return Plan(
            startDate = o.getString("startDate"),
            dailyNew = o.getInt("dailyNew"),
            intervals = (0 until o.getJSONArray("intervals").length()).map { o.getJSONArray("intervals").getInt(it) },
            maxDaily = o.getInt("maxDaily"),
            units = strings(o.getJSONArray("units")),
            done = done,
            removed = strings(o.optJSONArray("removed")).toSet(),
            skipped = skipped,
            todayDate = o.optString("todayDate", ""),
            todayTaskKeys = strings(o.optJSONArray("todayTaskKeys"))
        )
    }

    private fun tasksOf(a: JSONArray): List<PlanTask> = (0 until a.length()).map { i ->
        val o = a.getJSONObject(i)
        PlanTask(LocalDate.parse(o.getString("date")), o.getString("cid"), o.getString("uid"), o.getInt("stage"))
    }

    private fun dump(tasks: List<PlanTask>) =
        tasks.joinToString(",") { "${it.date}|${it.courseId}|${it.unitId}|${it.stage}" }

    private fun dumpDays(days: List<PlanDay>) =
        days.joinToString(" ; ") { d -> "${d.date}: ${dump(d.tasks)}" }

    private fun expectDays(a: JSONArray) = (0 until a.length()).joinToString(" ; ") { i ->
        val o = a.getJSONObject(i)
        "${o.getString("date")}: ${dump(tasksOf(o.getJSONArray("tasks")))}"
    }

    @Test
    fun `engine matches the shared web fixture`() {
        val cases = fixture.getJSONArray("cases")
        assertTrue("夹具里没有用例", cases.length() > 0)
        for (i in 0 until cases.length()) {
            val c = cases.getJSONObject(i)
            val name = c.getString("name")
            val plan = planOf(c.getJSONObject("plan"))
            val today = LocalDate.parse(c.getString("today"))
            val expect = c.getJSONObject("expect")

            assertEquals("$name build", expectDays(expect.getJSONArray("build")), dumpDays(PlanEngine.build(plan)))

            val stats = PlanEngine.stats(plan, today)
            val es = expect.getJSONObject("stats")
            assertEquals("$name totalUnits", es.getInt("totalUnits"), stats.totalUnits)
            assertEquals("$name totalTasks", es.getInt("totalTasks"), stats.totalTasks)
            assertEquals("$name doneTasks", es.getInt("doneTasks"), stats.doneTasks)
            assertEquals("$name learnDays", es.getInt("learnDays"), stats.learnDays)
            assertEquals("$name startDate", es.getString("startDate"), stats.startDate.toString())
            if (es.isNull("endDate")) {
                assertEquals("$name endDate", null, stats.endDate?.toString())
            } else {
                assertEquals("$name endDate", es.getString("endDate"), stats.endDate?.toString())
            }
            assertEquals("$name todayTasks", dump(tasksOf(es.getJSONArray("todayTasks"))), dump(stats.todayTasks))
            assertEquals("$name overdue", dump(tasksOf(es.getJSONArray("overdue"))), dump(stats.overdue))
            assertEquals("$name deferred", dump(tasksOf(es.getJSONArray("deferred"))), dump(stats.deferred))

            if (expect.has("today")) {
                assertEquals("$name today", dump(tasksOf(expect.getJSONArray("today"))), dump(PlanEngine.today(plan, today)))
            }
            if (expect.has("upcoming")) {
                val up = expect.getJSONObject("upcoming")
                val days = PlanEngine.upcoming(plan, LocalDate.parse(up.getString("from")), up.getInt("count"))
                assertEquals("$name upcoming", expectDays(up.getJSONArray("days")), dumpDays(days))
            }
        }
    }
}
