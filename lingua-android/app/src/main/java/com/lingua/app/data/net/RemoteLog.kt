package com.lingua.app.data.net

import android.content.Context
import android.os.Build
import android.util.Log
import java.io.File
import java.io.PrintWriter
import java.io.StringWriter
import java.net.HttpURLConnection
import java.net.URL
import java.text.SimpleDateFormat
import java.util.Date
import java.util.Locale
import java.util.concurrent.Executors
import java.util.concurrent.TimeUnit
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.withContext
import org.json.JSONObject

/**
 * 远程调试日志：应用自己维护环形缓冲（不依赖 READ_LOGS 权限），
 * 同时按行落盘到 files/logs/lingua-trace.log（2 MB 轮转），
 * 通过局域网资源站的 /api/app/log 上报，省掉 adb。
 */
object RemoteLog {
    private const val MAX_LINES = 3000
    private const val MAX_UPLOAD_LINES = 3000
    private const val MAX_FILE_BYTES = 2L * 1024 * 1024
    private const val FILE_NAME = "lingua-trace.log"
    private const val TAG = "LinguaTrace"
    private val lines = ArrayDeque<String>()
    private val stamp = SimpleDateFormat("MM-dd HH:mm:ss.SSS", Locale.US)
    private val reportStamp = SimpleDateFormat("yyyyMMdd-HHmmss-SSS", Locale.US)
    private val stampLock = Any()
    private val io = Executors.newSingleThreadExecutor { runnable ->
        Thread(runnable, "lingua-log").apply { isDaemon = true }
    }

    @Volatile
    private var logFile: File? = null

    @Volatile
    private var installed = false

    /** 初始化日志文件；进程内只执行一次，失败时退回纯内存缓冲。 */
    fun init(ctx: Context) {
        if (logFile != null) return
        synchronized(this) {
            if (logFile != null) return
            runCatching {
                val dir = File(ctx.filesDir, "logs").apply { mkdirs() }
                logFile = File(dir, FILE_NAME)
            }
        }
    }

    fun log(tag: String, msg: String) {
        val line = "${nowStamp()} $tag: $msg"
        runCatching { Log.i(tag, msg) }
        synchronized(lines) {
            lines.addLast(line)
            while (lines.size > MAX_LINES) lines.removeFirst()
        }
        io.execute { append(line) }
    }

    fun snapshot(max: Int = MAX_LINES): List<String> = synchronized(lines) {
        lines.toList().takeLast(max)
    }

    /** 把已排队的日志刷到磁盘，上传前调用，避免最后几行只留在内存。 */
    fun flush() {
        runCatching { io.submit {}.get(3, TimeUnit.SECONDS) }
    }

    /** 崩溃时把堆栈 + 最近日志写到 cache，下次启动自动上报。 */
    fun installCrashHandler(ctx: Context) {
        init(ctx)
        if (installed) return
        installed = true
        val previous = Thread.getDefaultUncaughtExceptionHandler()
        Thread.setDefaultUncaughtExceptionHandler { thread, error ->
            runCatching {
                val f = crashFile(ctx)
                f.writeText(buildCrashReport(ctx, error))
                Log.e(TAG, "crash saved: ${f.absolutePath}", error)
            }
            previous?.uncaughtException(thread, error)
        }
    }

    /** 启动时补传上次崩溃；成功就删掉，失败保留下次再传。 */
    suspend fun uploadPendingCrash(ctx: Context, host: String, port: Int): String? {
        if (host.isBlank()) return null
        // 用户不在场：不在 WiFi、或明显是别的网段就等下次，不为一次补传耗电
        LanNet.blockReason(ctx)?.let {
            log(TAG, "skip crash upload: $it")
            return null
        }
        if (!LanNet.isLikelySameLan(ctx, host)) {
            log(TAG, "skip crash upload: $host 与当前 WiFi 不同网段")
            return null
        }
        val f = crashFile(ctx)
        if (!f.isFile) return null
        return withContext(Dispatchers.IO) {
            val text = runCatching { f.readText() }.getOrNull() ?: return@withContext null
            val report = newReportId()
            val name = post(ctx, host, port, text, "crash", report)
            if (name != null) {
                f.delete()
                report
            } else {
                null
            }
        }
    }

    fun hasPendingCrash(ctx: Context): Boolean = crashFile(ctx).isFile

    /**
     * 手动上报：返回本次报告编号（R + 时间戳）。
     * 编号同时写进上报内容和本地 trace，用户只需把编号发出来即可定位。
     */
    suspend fun uploadSnapshot(
        ctx: Context,
        host: String,
        port: Int,
        note: String = ""
    ): Result<String> = withContext(Dispatchers.IO) {
        LanNet.blockReason(ctx)?.let {
            return@withContext Result.failure(IllegalStateException(it))
        }
        try {
            flush()
            val report = newReportId()
            val body = buildString {
                appendLine(deviceHeader(ctx))
                appendLine("report: $report")
                appendLine("time: ${nowStamp()}")
                if (note.isNotBlank()) appendLine("note: $note")
                appendLine("---- trace ----")
                mergedTrace().forEach { appendLine(it) }
            }
            val serverName = post(ctx, host, port, body, "manual", report)
                ?: return@withContext Result.failure(
                    IllegalStateException("上传失败，先确认资源站地址与端口")
                )
            log(TAG, "upload ok report=$report server=$serverName")
            Result.success(report)
        } catch (e: Exception) {
            Result.failure(e)
        }
    }

    /** 优先用落盘的文件尾部；文件不可用时退回内存环形缓冲。 */
    private fun mergedTrace(): List<String> {
        val persisted = tailFromFile(MAX_UPLOAD_LINES)
        if (persisted.isEmpty()) return snapshot(MAX_UPLOAD_LINES)
        val seen = persisted.toHashSet()
        val extra = snapshot(MAX_UPLOAD_LINES).filterNot { it in seen }
        return (persisted + extra).takeLast(MAX_UPLOAD_LINES)
    }

    private fun tailFromFile(max: Int): List<String> {
        val f = logFile ?: return emptyList()
        if (!f.isFile) return emptyList()
        return runCatching { f.readLines().takeLast(max) }.getOrDefault(emptyList())
    }

    private fun append(line: String) {
        val f = logFile ?: return
        runCatching {
            if (f.length() > MAX_FILE_BYTES) {
                val old = File(f.parentFile, "$FILE_NAME.1")
                old.delete()
                f.renameTo(old)
            }
            f.appendText(line + "\n", Charsets.UTF_8)
        }
    }

    internal fun newReportId(): String = synchronized(stampLock) {
        "R" + reportStamp.format(Date())
    }

    private fun nowStamp(): String = synchronized(stampLock) { stamp.format(Date()) }

    private fun post(
        ctx: Context,
        host: String,
        port: Int,
        text: String,
        kind: String,
        report: String
    ): String? {
        val base = LanClient().baseUrl(host, port)
        val payload = JSONObject()
            .put("kind", kind)
            .put("report", report)
            .put("device", "${Build.MANUFACTURER} ${Build.MODEL}")
            .put("android", "Android ${Build.VERSION.RELEASE} (SDK ${Build.VERSION.SDK_INT})")
            .put(
                "app",
                "${AppUpdater.currentVersionName(ctx)} (${AppUpdater.currentVersionCode(ctx)})"
            )
            .put("text", text)
        val conn = (URL("$base/api/app/log").openConnection() as HttpURLConnection).apply {
            requestMethod = "POST"
            connectTimeout = 8_000
            readTimeout = 30_000
            doOutput = true
            setRequestProperty("Content-Type", "application/json; charset=utf-8")
            setRequestProperty("User-Agent", "Lingua/1.0 (personal study)")
        }
        return try {
            conn.outputStream.use { it.write(payload.toString().toByteArray(Charsets.UTF_8)) }
            val code = conn.responseCode
            if (code !in 200..299) {
                log(TAG, "post $kind -> HTTP $code")
                null
            } else {
                val txt = conn.inputStream.bufferedReader(Charsets.UTF_8).use { it.readText() }
                JSONObject(txt).optString("file").ifBlank { "ok" }
            }
        } catch (e: Exception) {
            log(TAG, "post $kind failed: ${e.message}")
            null
        } finally {
            conn.disconnect()
        }
    }

    private fun deviceHeader(ctx: Context): String =
        "device: ${Build.MANUFACTURER} ${Build.MODEL}\n" +
            "android: ${Build.VERSION.RELEASE} (SDK ${Build.VERSION.SDK_INT})\n" +
            "app: ${AppUpdater.currentVersionName(ctx)} (${AppUpdater.currentVersionCode(ctx)})"

    private fun buildCrashReport(ctx: Context, error: Throwable): String {
        val sw = StringWriter()
        error.printStackTrace(PrintWriter(sw))
        return buildString {
            appendLine(deviceHeader(ctx))
            appendLine("report: ${newReportId()}")
            appendLine("time: ${nowStamp()}")
            appendLine("---- crash ----")
            appendLine(sw.toString())
            appendLine("---- recent logs ----")
            snapshot(500).forEach { appendLine(it) }
        }
    }

    private fun crashFile(ctx: Context) = File(ctx.cacheDir, "last-crash.txt")
}
