package com.lingua.app.data.store

import android.annotation.SuppressLint
import android.content.Context
import com.lingua.app.data.course.CourseHolder
import com.lingua.app.data.course.CourseParser
import com.lingua.app.data.course.CourseRegistry
import com.lingua.app.data.net.LanClient
import com.lingua.app.data.net.LanDiscovery
import com.lingua.app.data.net.PrefetchController
import com.lingua.app.data.net.RemoteLog

/** 同一进程内 Activity 与 MediaSessionService 共享同一份状态与缓存实例。 */
object AppGraph {
    @Volatile
    private var initialized = false

    lateinit var store: Store
        private set
    lateinit var cache: MediaCache
        private set
    // CourseRegistry 只持有 applicationContext，生命周期与进程一致，不构成泄漏。
    @SuppressLint("StaticFieldLeak")
    lateinit var registry: CourseRegistry
        private set
    lateinit var prefetch: PrefetchController
        private set
    lateinit var lan: LanClient
        private set
    lateinit var lanDiscovery: LanDiscovery
        private set

    fun init(ctx: Context) {
        if (initialized) return
        synchronized(this) {
            if (initialized) return
            val app = ctx.applicationContext
            store = Store(app)
            cache = MediaCache(app)
            registry = CourseRegistry(app)
            prefetch = PrefetchController()
            lan = LanClient()
            lanDiscovery = LanDiscovery()

            val settings = store.state.value.settings
            // 不内置任何教材：只从用户导入的课程注册表恢复上次课程
            val initial = registry.get(settings.activeCourseId)
                ?: CourseParser.empty()
            CourseHolder.use(initial)
            RemoteLog.log(
                "AppGraph",
                "init course=${initial.id} units=${initial.units.size} " +
                    "savedCourses=${registry.all().size} " +
                    "lan=${settings.lanHost.ifBlank { "-" }}:${settings.lanPort}"
            )
            initialized = true
        }
    }
}
