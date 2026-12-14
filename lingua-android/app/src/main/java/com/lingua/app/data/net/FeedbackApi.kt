package com.lingua.app.data.net

import android.content.Context
import android.os.Build
import com.lingua.app.data.store.Feedback
import com.lingua.app.player.PlaybackBus
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.withContext
import org.json.JSONObject
import java.net.HttpURLConnection
import java.net.URL

/** 意见反馈的 POST / GET，超时与地址范式照 RemoteLog.post / AppUpdater.check。 */
object FeedbackApi {

    internal fun feedbackFrom(o: JSONObject): Feedback = Feedback(
        id = o.optString("id", ""),
        text = o.optString("text", ""),
        contact = o.optString("contact", ""),
        withDiag = o.optBoolean("withDiag", true),
        status = o.optString("status", "draft").ifBlank { "draft" },
        createdAt = o.optLong("createdAt", 0L),
        updatedAt = o.optLong("updatedAt", 0L),
        reply = o.optString("reply", "")
    )

    suspend fun submit(
        ctx: Context,
        host: String,
        port: Int,
        f: Feedback,
        screen: String
    ): Result<Feedback> = withContext(Dispatchers.IO) {
        LanNet.blockReason(ctx)?.let {
            return@withContext Result.failure(IllegalStateException(it))
        }
        val playing = PlaybackBus.state.value
        val diag = JSONObject()
            .put("appVersion", AppUpdater.currentVersionName(ctx))
            .put("versionCode", AppUpdater.currentVersionCode(ctx))
            .put("device", "${Build.MANUFACTURER} ${Build.MODEL}")
            .put("android", "Android ${Build.VERSION.RELEASE} (SDK ${Build.VERSION.SDK_INT})")
            .put("screen", screen)
            .put(
                "playing",
                if (playing.unitId.isBlank()) "" else "${playing.courseId}|${playing.unitId}"
            )
            .put("reportId", RemoteLog.newReportId())
        val payload = JSONObject()
            .put("id", f.id)
            .put("text", f.text)
            .put("contact", f.contact)
            .put("withDiag", f.withDiag)
            .put("status", "sent")
            .put("createdAt", f.createdAt)
            .put("updatedAt", System.currentTimeMillis())
            .put("reply", f.reply)
        if (f.withDiag) payload.put("diag", diag)
        try {
            val text = request(
                "POST",
                LanClient().baseUrl(host, port) + "/api/feedback",
                payload.toString()
            )
            val o = JSONObject(text)
            val item = o.optJSONObject("item")?.let { feedbackFrom(it) }
                ?: f.copy(status = "sent", updatedAt = f.updatedAt)
            Result.success(item.copy(status = o.optString("status", item.status)))
        } catch (e: Exception) {
            RemoteLog.log("Feedback", "submit failed: ${e.message}")
            Result.failure(e)
        }
    }

    suspend fun list(
        ctx: Context,
        host: String,
        port: Int,
        since: Long
    ): Result<List<Feedback>> = withContext(Dispatchers.IO) {
        LanNet.blockReason(ctx)?.let {
            return@withContext Result.failure(IllegalStateException(it))
        }
        try {
            val url = LanClient().baseUrl(host, port) +
                "/api/feedback?since=$since&limit=200"
            val items = JSONObject(request("GET", url, null))
                .optJSONArray("items")
            val out = mutableListOf<Feedback>()
            if (items != null) {
                for (i in 0 until items.length()) {
                    items.optJSONObject(i)?.let { out += feedbackFrom(it) }
                }
            }
            Result.success(out)
        } catch (e: Exception) {
            RemoteLog.log("Feedback", "list failed: ${e.message}")
            Result.failure(e)
        }
    }

    private fun request(method: String, url: String, body: String?): String {
        val conn = (URL(url).openConnection() as HttpURLConnection).apply {
            requestMethod = method
            connectTimeout = 8_000
            readTimeout = 30_000
            setRequestProperty("Content-Type", "application/json; charset=utf-8")
            setRequestProperty("User-Agent", "Lingua/1.0 (personal study)")
            if (body != null) doOutput = true
        }
        return try {
            if (body != null) {
                conn.outputStream.use { it.write(body.toByteArray(Charsets.UTF_8)) }
            }
            if (conn.responseCode !in 200..299) {
                throw IllegalStateException("HTTP ${conn.responseCode}")
            }
            conn.inputStream.bufferedReader(Charsets.UTF_8).use { it.readText() }
        } finally {
            conn.disconnect()
        }
    }
}
