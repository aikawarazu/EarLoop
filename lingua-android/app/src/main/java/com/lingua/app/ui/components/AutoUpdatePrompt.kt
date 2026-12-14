package com.lingua.app.ui.components

import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.LinearProgressIndicator
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.setValue
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import com.lingua.app.data.net.AppUpdateInfo
import com.lingua.app.data.net.AppUpdater
import com.lingua.app.ui.theme.Brand
import com.lingua.app.ui.theme.InkMuted
import com.lingua.app.ui.theme.InkPrimary
import kotlinx.coroutines.delay
import kotlinx.coroutines.launch

/**
 * 打开 App 后自动检查局域网更新。
 * 检查失败保持安静，只有确实存在新版本时才打断用户。
 */
@Composable
fun AutoUpdatePrompt(host: String, port: Int) {
    if (host.isBlank()) return
    val ctx = LocalContext.current
    var info by remember { mutableStateOf<AppUpdateInfo?>(null) }
    var dismissed by remember { mutableStateOf(false) }

    LaunchedEffect(host, port) {
        delay(1_200L)
        AppUpdater.check(ctx, host, port).onSuccess {
            if (it != null) info = it
        }
    }

    val update = info
    if (update == null || dismissed) return
    AppUpdateDialog(update, host, port, onDismiss = { dismissed = true })
}

/** 统一的更新对话框：冷启动提示和「我的 → App 更新」共用，下载安装逻辑只留一份。 */
@Composable
fun AppUpdateDialog(
    info: AppUpdateInfo,
    host: String,
    port: Int,
    onDismiss: () -> Unit
) {
    val ctx = LocalContext.current
    val scope = rememberCoroutineScope()
    var downloading by remember { mutableStateOf(false) }
    var progress by remember { mutableStateOf(0f) }
    var message by remember { mutableStateOf<String?>(null) }

    AlertDialog(
        onDismissRequest = { if (!downloading) onDismiss() },
        title = {
            Text(
                "发现新版本 ${info.versionName}",
                fontWeight = FontWeight.SemiBold
            )
        },
        text = {
            Column {
                Text(
                    "当前 ${AppUpdater.currentVersionName(ctx)} → ${info.versionName}",
                    fontSize = 12.sp,
                    color = InkMuted
                )
                if (info.notes.isNotBlank()) {
                    Text(
                        info.notes,
                        fontSize = 13.sp,
                        lineHeight = 20.sp,
                        color = InkPrimary,
                        modifier = Modifier.padding(top = 10.dp)
                    )
                }
                if (info.size > 0L) {
                    Text(
                        "安装包 ${"%.1f".format(info.size / 1024f / 1024f)} MB",
                        fontSize = 11.sp,
                        color = InkMuted,
                        modifier = Modifier.padding(top = 8.dp)
                    )
                }
                if (downloading) {
                    LinearProgressIndicator(
                        progress = { progress / 100f },
                        color = Brand,
                        modifier = Modifier.fillMaxWidth().padding(top = 14.dp)
                    )
                    Text(
                        "正在下载 ${progress.toInt()}%",
                        fontSize = 11.sp,
                        color = InkMuted,
                        modifier = Modifier.padding(top = 6.dp)
                    )
                }
                message?.let {
                    Text(
                        it,
                        fontSize = 11.sp,
                        color = InkMuted,
                        modifier = Modifier.padding(top = 10.dp)
                    )
                }
                if (message == null && !downloading) {
                    Spacer(Modifier.height(4.dp))
                    Text(
                        "下载完成后会打开系统安装页面。",
                        fontSize = 11.sp,
                        color = InkMuted
                    )
                }
            }
        },
        confirmButton = {
            TextButton(
                enabled = !downloading,
                onClick = {
                    downloading = true
                    progress = 0f
                    message = null
                    scope.launch {
                        AppUpdater.download(ctx, info, host, port) { p -> progress = p }
                            .fold(
                                onSuccess = { apk ->
                                    downloading = false
                                    if (AppUpdater.canInstall(ctx)) {
                                        runCatching { AppUpdater.install(ctx, apk) }
                                            .onFailure {
                                                message = "无法打开安装器：${it.message}"
                                            }
                                    } else {
                                        message = "请允许「安装未知应用」，授权后再回来点立即更新"
                                        AppUpdater.openInstallPermission(ctx)
                                    }
                                },
                                onFailure = {
                                    downloading = false
                                    message = "更新失败：${it.message ?: "检查局域网连接"}"
                                }
                            )
                    }
                }
            ) { Text(if (downloading) "下载中…" else "立即更新") }
        },
        dismissButton = {
            TextButton(
                enabled = !downloading,
                onClick = onDismiss
            ) { Text("稍后") }
        }
    )
}
