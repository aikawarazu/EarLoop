package com.lingua.app.data.net

import com.lingua.app.data.course.AudioTrack
import com.lingua.app.data.course.CourseHolder
import com.lingua.app.data.course.CoursePackage
import com.lingua.app.data.course.SubtitlePack
import com.lingua.app.data.store.AppGraph
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.Job
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.launch
import kotlinx.coroutines.sync.Mutex
import kotlinx.coroutines.sync.withLock

/** 批量缓存进度。 */
data class CacheJob(
    val courseId: String,
    val title: String,
    val total: Int,
    val done: Int,
    val failed: Int,
    val currentLabel: String = "",
    val textOnly: Boolean = false,
    val running: Boolean = false,
    val message: String? = null
) {
    val fraction: Float get() = if (total <= 0) 0f else (done.toFloat() / total).coerceIn(0f, 1f)
}

/**
 * 顺序预取一门课程的全部音频与字幕。
 * 一次只跑一个任务：整门课批量缓存本来就是后台长任务，并发反而抢带宽。
 */
class PrefetchController {
    private val _job = MutableStateFlow<CacheJob?>(null)
    val job: StateFlow<CacheJob?> = _job

    private val scope = CoroutineScope(SupervisorJob() + Dispatchers.IO)
    private val mutex = Mutex()
    private var worker: Job? = null

    fun isRunning(): Boolean = worker?.isActive == true

    fun cancel() {
        worker?.cancel()
        worker = null
        _job.value = _job.value?.copy(running = false, message = "已停止")
    }

    fun clear() {
        if (!isRunning()) _job.value = null
    }

    /**
     * 前台等着它跑完，用于「导入并缓存」这种一条龙操作。返回失败条数。
     * 已有任务在跑时直接跳过（返回 -1），避免批量导入被后台缓存卡住。
     */
    suspend fun cacheNow(courseId: String, title: String = "",
                         withAudio: Boolean = true): Int {
        if (!mutex.tryLock()) return -1
        try {
            val pkg = AppGraph.registry.get(courseId) ?: return -1
            return try {
                run(pkg, title.ifBlank { pkg.title }, withAudio)
            } catch (e: CancellationException) {
                throw e
            } catch (e: Exception) {
                _job.value = _job.value?.copy(running = false, message = e.message ?: "缓存失败")
                -1
            }
        } finally {
            mutex.unlock()
        }
    }

    /** 只更新课程包里所有字幕包的 LRC，不下载音频；用于“只更新文本”。 */
    suspend fun cacheTextNow(courseId: String, title: String = ""): Int =
        cacheNow(courseId, title, withAudio = false)

    /** 缓存单课（不依赖播放服务是否已启动）。 */
    fun cacheUnit(unitId: String, courseId: String = CourseHolder.course.id) {
        if (isRunning()) return
        val pkg = AppGraph.registry.get(courseId) ?: return
        val u = pkg.units.firstOrNull { it.id == unitId } ?: return
        val variant = AppGraph.store.state.value.settings.variant
        val t = CourseHolder.trackOf(u, variant)
        _job.value = CacheJob(pkg.id, pkg.title, 1, 0, 0, u.title, running = true)
        scope.launch {
            var ok = false
            try {
                t.packs().forEach { p ->
                    val url = pkg.absolute(p.file)
                    if (url.isNotBlank()) {
                        AppGraph.cache.ensureLrc(url, pkg.id, u.id, lrcKey(t, p))
                    }
                }
                ok = AppGraph.cache.ensureAudio(pkg.absolute(t.url), pkg.id, u.id,
                    t.variant, t.extension()) != null
            } catch (e: CancellationException) {
                throw e
            } catch (e: Exception) {
                ok = false
            }
            _job.value = CacheJob(
                pkg.id, pkg.title, 1, 1, if (ok) 0 else 1,
                running = false,
                message = if (ok) "已缓存 ${u.title}" else "缓存失败，稍后重试"
            )
        }
    }

    /** 后台跑，UI 通过 [job] 看进度。 */
    fun cacheInBackground(courseId: String, title: String = "") {
        if (isRunning()) return
        val pkg = AppGraph.registry.get(courseId) ?: return
        worker = scope.launch {
            mutex.withLock {
                runCatching { run(pkg, title.ifBlank { pkg.title }) }
            }
        }
    }

    private fun lrcKey(t: AudioTrack, p: SubtitlePack): String =
        if (p.id == AudioTrack.DEFAULT_PACK_ID) t.variant else "${t.variant}#${p.id}"

    private suspend fun run(pkg: CoursePackage, title: String,
                            withAudio: Boolean = true): Int {
        val variant = AppGraph.store.state.value.settings.variant
        val units = pkg.units
        var done = 0
        var failed = 0
        _job.value = CacheJob(pkg.id, title, units.size, 0, 0,
            textOnly = !withAudio, running = true)
        try {
            units.forEach { u ->
                val track = CourseHolder.trackOf(u, variant)
                _job.value = CacheJob(
                    courseId = pkg.id,
                    title = title,
                    total = units.size,
                    done = done + failed,
                    failed = failed,
                    currentLabel = u.title.ifBlank { u.id },
                    textOnly = !withAudio,
                    running = true
                )
                // 多字幕包都要更新；纯文本模式强制重拉，避免同 URL 命中旧缓存。
                val packs = track.packs()
                var lrcOk = packs.isEmpty()
                packs.forEach { p ->
                    val lrcUrl = pkg.absolute(p.file)
                    if (lrcUrl.isNotBlank()) {
                        val key = lrcKey(track, p)
                        val text = if (withAudio) {
                            AppGraph.cache.ensureLrc(lrcUrl, pkg.id, u.id, key)
                        } else {
                            AppGraph.cache.refreshLrc(lrcUrl, pkg.id, u.id, key)
                        }
                        if (text != null) lrcOk = true
                    }
                }
                val ok = if (withAudio) {
                    val audioUrl = pkg.absolute(track.url)
                    if (audioUrl.isBlank()) lrcOk else {
                        AppGraph.cache.ensureAudio(audioUrl, pkg.id, u.id,
                            track.variant, track.extension()) != null
                    }
                } else {
                    lrcOk
                }
                if (ok) done++ else failed++
            }
            val message = if (!withAudio) {
                if (failed == 0) "已更新 ${units.size} 课字幕"
                else "$failed 课字幕更新失败，可重试"
            } else if (failed == 0) {
                "已缓存 ${units.size} 课"
            } else {
                "$failed 课缓存失败，可重试"
            }
            _job.value = CacheJob(
                courseId = pkg.id,
                title = title,
                total = units.size,
                done = units.size,
                failed = failed,
                textOnly = !withAudio,
                running = false,
                message = message
            )
            return failed
        } catch (e: CancellationException) {
            _job.value = CacheJob(
                courseId = pkg.id,
                title = title,
                total = units.size,
                done = done,
                failed = failed,
                textOnly = !withAudio,
                running = false,
                message = "已停止"
            )
            throw e
        }
    }
}
