package com.lingua.app

import android.Manifest
import android.content.ComponentName
import android.content.pm.PackageManager
import android.os.Build
import android.os.Bundle
import androidx.activity.ComponentActivity
import androidx.activity.compose.setContent
import androidx.core.content.ContextCompat
import androidx.core.view.WindowCompat
import androidx.media3.session.MediaController
import androidx.media3.session.SessionToken
import com.lingua.app.data.store.AppGraph
import com.lingua.app.player.PlaybackService
import com.lingua.app.ui.LinguaApp
import com.lingua.app.ui.theme.LinguaTheme

class MainActivity : ComponentActivity() {

    private var controller: MediaController? = null

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        WindowCompat.setDecorFitsSystemWindows(window, false)
        AppGraph.init(this)

        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.TIRAMISU &&
            checkSelfPermission(Manifest.permission.POST_NOTIFICATIONS) != PackageManager.PERMISSION_GRANTED
        ) {
            requestPermissions(arrayOf(Manifest.permission.POST_NOTIFICATIONS), 1001)
        }

        // 连接 MediaController 会拉起标准 MediaSessionService：
        // 锁屏 / 通知栏媒体控件由 SystemUI 渲染，应用不自绘。
        val token = SessionToken(this, ComponentName(this, PlaybackService::class.java))
        val future = MediaController.Builder(this, token).buildAsync()
        future.addListener(
            {
                try {
                    controller = future.get()
                } catch (e: Exception) {
                    // 连接失败不阻塞本地播放，UI 仍可用
                }
            },
            ContextCompat.getMainExecutor(this)
        )

        setContent {
            LinguaTheme {
                LinguaApp()
            }
        }
    }

    override fun onDestroy() {
        controller?.release()
        controller = null
        super.onDestroy()
    }
}
