package com.lingua.app.data.net

import android.content.Context
import android.content.Intent
import android.net.Uri
import android.os.Build
import android.provider.Settings
import androidx.core.content.FileProvider
import java.io.File
import java.net.HttpURLConnection
import java.net.URL
import java.net.URLEncoder
import java.security.MessageDigest
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.withContext
import org.json.JSONObject

/** 资源站 /api/app/version 返回的新版本信息。 */
data class AppUpdateInfo(
    val versionCode: Int,
    val versionName: String,
    val path: String,
    val size: Long,
    val sha256: String,
    val notes: String,
    val mandatory: Boolean
)

/**
 * 局域网自更新：只依赖 Hub 的 /api/app/version 与静态 APK。
 * 下载到 cacheDir/updates，校验大小与 sha256 后交给系统安装器。
 */
object AppUpdater {

    fun currentVersionCode(ctx: Context): Int {
        val pi = ctx.packageManager.getPackageInfo(ctx.packageName, 0)
        return if (Build.VERSION.SDK_INT >= 28) {
            pi.longVersionCode.toInt()
        } else {
            @Suppress("DEPRECATION")
            pi.versionCode
        }
    }

    fun currentVersionName(ctx: Context): String =
        ctx.packageManager.getPackageInfo(ctx.packageName, 0).versionName ?: "?"

    /** null = 已是最新；失败 = 服务端/网络问题。 */
    suspend fun check(ctx: Context, host: String, port: Int): Result<AppUpdateInfo?> =
        withContext(Dispatchers.IO) {
            LanNet.blockReason(ctx)?.let {
                RemoteLog.log("Update", "skip check: $it")
                return@withContext Result.failure(IllegalStateException(it))
            }
            try {
                val base = LanClient().baseUrl(host, port)
                RemoteLog.log("Update", "check $base")
                val conn = connect("$base/api/app/version", 8_000)
                val text = try {
                    if (conn.responseCode !in 200..299) {
                        return@withContext Result.failure(
                            IllegalStateException("HTTP ${conn.responseCode}")
                        )
                    }
                    conn.inputStream.bufferedReader(Charsets.UTF_8).use { it.readText() }
                } finally {
                    conn.disconnect()
                }
                val o = JSONObject(text)
                if (o.has("error")) {
                    return@withContext Result.failure(
                        IllegalStateException(o.optString("error"))
                    )
                }
                val code = o.optInt("versionCode", 0)
                val path = o.optString("path").ifBlank { o.optString("apk") }
                if (code <= 0 || path.isBlank()) {
                    return@withContext Result.failure(
                        IllegalStateException("服务端没有可用的版本信息")
                    )
                }
                if (code <= currentVersionCode(ctx)) {
                    RemoteLog.log("Update", "already latest local=${currentVersionCode(ctx)}")
                    return@withContext Result.success(null)
                }
                RemoteLog.log(
                    "Update",
                    "new version ${o.optString("versionName", code.toString())}($code) path=$path"
                )
                Result.success(
                    AppUpdateInfo(
                        versionCode = code,
                        versionName = o.optString("versionName", code.toString()),
                        path = path,
                        size = o.optLong("size", 0L),
                        sha256 = o.optString("sha256"),
                        notes = o.optString("notes"),
                        mandatory = o.optBoolean("mandatory", false)
                    )
                )
            } catch (e: Exception) {
                Result.failure(e)
            }
        }

    suspend fun download(
        ctx: Context,
        info: AppUpdateInfo,
        host: String,
        port: Int,
        onProgress: (Float) -> Unit = {}
    ): Result<File> = withContext(Dispatchers.IO) {
        LanNet.blockReason(ctx)?.let {
            RemoteLog.log("Update", "skip download: $it")
            return@withContext Result.failure(IllegalStateException(it))
        }
        val dir = File(ctx.cacheDir, "updates").apply { mkdirs() }
        val target = File(dir, "lingua-${info.versionCode}.apk")
        if (target.isFile && target.length() > 0L &&
            (info.size <= 0L || target.length() == info.size) &&
            (info.sha256.isBlank() || sha256(target) == info.sha256)
        ) {
            return@withContext Result.success(target)
        }
        val tmp = File(dir, "lingua-${info.versionCode}.apk.part")
        RemoteLog.log("Update", "download ${info.path} size=${info.size}")
        try {
            val base = LanClient().baseUrl(host, port)
            val encoded = info.path.trimStart('/').split('/').joinToString("/") {
                URLEncoder.encode(it, "UTF-8").replace("+", "%20")
            }
            val conn = connect("$base/$encoded", 300_000)
            if (conn.responseCode !in 200..299) {
                conn.disconnect()
                return@withContext Result.failure(
                    IllegalStateException("下载失败 HTTP ${conn.responseCode}")
                )
            }
            val total = conn.contentLengthLong.takeIf { it > 0 } ?: info.size
            var got = 0L
            conn.inputStream.use { input ->
                tmp.outputStream().use { out ->
                    val buf = ByteArray(1 shl 16)
                    while (true) {
                        val n = input.read(buf)
                        if (n <= 0) break
                        out.write(buf, 0, n)
                        got += n
                        if (total > 0) onProgress((got * 100f / total).coerceIn(0f, 100f))
                    }
                }
            }
            conn.disconnect()
            if (info.size > 0L && tmp.length() != info.size) {
                tmp.delete()
                return@withContext Result.failure(IllegalStateException("下载不完整"))
            }
            if (info.sha256.isNotBlank() && sha256(tmp) != info.sha256) {
                tmp.delete()
                return@withContext Result.failure(IllegalStateException("APK 校验失败"))
            }
            if (target.exists()) target.delete()
            tmp.renameTo(target)
            RemoteLog.log("Update", "downloaded ${target.name} (${target.length()} B)")
            Result.success(target)
        } catch (e: Exception) {
            tmp.delete()
            RemoteLog.log("Update", "download failed: ${e.message}")
            Result.failure(e)
        }
    }

    fun canInstall(ctx: Context): Boolean =
        Build.VERSION.SDK_INT < 26 || ctx.packageManager.canRequestPackageInstalls()

    fun openInstallPermission(ctx: Context) {
        val i = Intent(
            Settings.ACTION_MANAGE_UNKNOWN_APP_SOURCES,
            Uri.parse("package:${ctx.packageName}")
        )
        i.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)
        runCatching { ctx.startActivity(i) }
    }

    fun install(ctx: Context, file: File) {
        RemoteLog.log("Update", "install ${file.name}")
        val uri = FileProvider.getUriForFile(ctx, "${ctx.packageName}.fileprovider", file)
        val i = Intent(Intent.ACTION_VIEW).apply {
            setDataAndType(uri, "application/vnd.android.package-archive")
            addFlags(Intent.FLAG_ACTIVITY_NEW_TASK or Intent.FLAG_GRANT_READ_URI_PERMISSION)
        }
        ctx.startActivity(i)
    }

    private fun connect(target: String, readTimeout: Int): HttpURLConnection =
        (URL(target).openConnection() as HttpURLConnection).apply {
            connectTimeout = 8_000
            this.readTimeout = readTimeout
            instanceFollowRedirects = true
            setRequestProperty("User-Agent", "Lingua/1.0 (personal study)")
            setRequestProperty("Accept", "*/*")
        }

    private fun sha256(file: File): String {
        val digest = MessageDigest.getInstance("SHA-256")
        file.inputStream().use { input ->
            val buf = ByteArray(1 shl 20)
            while (true) {
                val n = input.read(buf)
                if (n <= 0) break
                digest.update(buf, 0, n)
            }
        }
        return digest.digest().joinToString("") { "%02x".format(it) }
    }
}
