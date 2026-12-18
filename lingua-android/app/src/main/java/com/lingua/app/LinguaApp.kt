package com.lingua.app

import android.app.Application
import com.lingua.app.data.net.AppUpdater
import com.lingua.app.data.net.LanNet
import com.lingua.app.data.net.RemoteLog
import com.lingua.app.data.store.AppGraph
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.launch

/**
 * 进程入口：先挂崩溃收集，再初始化 AppGraph，
 * 这样启动阶段的异常也能落盘，并在下次启动补报到局域网资源站。
 */
class LinguaApp : Application() {

    private val scope = CoroutineScope(SupervisorJob() + Dispatchers.IO)

    override fun onCreate() {
        RemoteLog.installCrashHandler(this)
        super.onCreate()
        AppGraph.init(this)
        RemoteLog.log(
            "App",
            "start ${AppUpdater.currentVersionName(this)} (${AppUpdater.currentVersionCode(this)})"
        )

        val settings = AppGraph.store.state.value.settings
        if (settings.lanHost.isBlank()) return
        // 只在 WiFi 下补传；移动数据/断网时不启协程，也不碰 socket
        if (!LanNet.isOnWifi(this)) {
            RemoteLog.log("App", "skip crash upload: 当前不是 WiFi")
            return
        }
        scope.launch {
            val saved = RemoteLog.uploadPendingCrash(
                this@LinguaApp,
                settings.lanHost,
                settings.lanPort
            )
            if (saved != null) RemoteLog.log("App", "上次崩溃已上报：$saved")
        }
    }
}
