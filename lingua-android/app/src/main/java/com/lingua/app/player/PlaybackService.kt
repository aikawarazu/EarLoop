package com.lingua.app.player

import android.app.Notification
import android.app.PendingIntent
import android.content.BroadcastReceiver
import android.content.Context
import android.content.Intent
import android.content.IntentFilter
import android.media.AudioDeviceCallback
import android.media.AudioDeviceInfo
import android.media.AudioManager
import android.net.Uri
import android.os.Bundle
import android.os.Handler
import android.os.Looper
import android.os.SystemClock
import androidx.core.content.ContextCompat
import androidx.media3.common.AudioAttributes
import androidx.media3.common.C
import androidx.media3.common.ForwardingPlayer
import androidx.media3.common.MediaItem
import androidx.media3.common.MediaMetadata
import androidx.media3.common.PlaybackException
import androidx.media3.common.Player
import androidx.media3.exoplayer.DefaultLoadControl
import androidx.media3.exoplayer.ExoPlayer
import androidx.media3.session.CommandButton
import androidx.media3.session.DefaultMediaNotificationProvider
import androidx.media3.session.MediaNotification
import androidx.media3.session.MediaSession
import androidx.media3.session.MediaSessionService
import com.google.common.collect.ImmutableList
import com.lingua.app.BuildConfig
import com.lingua.app.MainActivity
import com.lingua.app.data.course.AudioTrack
import com.lingua.app.data.course.Chapter
import com.lingua.app.data.course.Chaptering
import com.lingua.app.data.course.CourseHolder
import com.lingua.app.data.course.CourseUnit
import com.lingua.app.data.course.LrcParser
import com.lingua.app.data.course.Segment
import com.lingua.app.data.course.Segmentation
import com.lingua.app.data.course.SubtitlePack
import com.lingua.app.data.net.RemoteLog
import com.lingua.app.data.plan.PlanTask
import com.lingua.app.data.store.AppGraph
import com.lingua.app.data.store.MediaCache
import com.lingua.app.data.store.Ref
import com.lingua.app.data.store.Store
import com.lingua.app.data.store.SubtitleOffset
import com.lingua.app.ui.screens.sentenceNavigationTarget
import com.lingua.app.ui.screens.shouldExitAbRange
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.Job
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.cancel
import kotlinx.coroutines.launch

/** seek 落位容差：Media3 SEEK discontinuity 与轮询复核共用的允许偏差。 */
private const val SEEK_SETTLED_TOLERANCE_MS = 120L
/** seek 超时兜底：事件缺失时最长等待时间。 */
private const val SEEK_GUARD_MS = 2_000L
/** 起播超时：超过它还没真正出声，自动推进时跳到下一条。 */
private const val LOAD_TIMEOUT_MS = 10_000L
/** 连续几条加载失败后停下，避免弱网下无限跳。 */
private const val LOAD_STALL_LIMIT = 3

internal data class TimelineRequest(
    val courseId: String,
    val unitId: String,
    val trackId: String,
    val packId: String
) {
    fun matches(courseId: String, unitId: String, trackId: String, packId: String): Boolean =
        this.courseId == courseId && this.unitId == unitId &&
            this.trackId == trackId && this.packId == packId
}

/**
 * 标准 MediaSessionService：应用只发布 MediaSession / MediaMetadata，
 * 通知栏与锁屏媒体控件交给 SystemUI 渲染，不自绘、不覆盖锁屏。
 */
class PlaybackService : MediaSessionService() {

    private var player: ExoPlayer? = null
    private var routingPlayer: RoutingPlayer? = null
    private var mediaSession: MediaSession? = null
    private val store: Store get() = AppGraph.store
    private val cache: MediaCache get() = AppGraph.cache

    private val scope = CoroutineScope(SupervisorJob() + Dispatchers.Main.immediate)
    private val handler = Handler(Looper.getMainLooper())
    private var noisyReceiver: BroadcastReceiver? = null
    private var loadJob: Job? = null

    /** 蓝牙连上/断开时刷新一次媒体元数据，车机不用等下一句才纠正。 */
    private val audioDeviceCallback = object : AudioDeviceCallback() {
        override fun onAudioDevicesAdded(addedDevices: Array<out AudioDeviceInfo>) {
            publishMetadata()
        }

        override fun onAudioDevicesRemoved(removedDevices: Array<out AudioDeviceInfo>) {
            publishMetadata()
        }
    }

    private var unit: CourseUnit? = null
    private var track: AudioTrack? = null
    /**
     * LRC 原始时间轴（未加偏移）。[segments] 是它按「字幕偏移」设置平移后的视图，
     * 句尾判定、跳句、精听高亮都只用 [segments]，因此偏移对全链路一致生效。
     */
    private var baseSegments: List<Segment> = emptyList()
    private var segments: List<Segment> = emptyList()

    /** 当前字幕包的大章（章节循环与切章的边界）。 */
    private var chapters: List<Chapter> = emptyList()

    private var currentSeg = 0

    /** 当前句已经读过几遍（配合 settings.sentenceRepeat 的「每句 n 遍」）。 */
    private var segRepeat = 0

    /** A-B 复读区间；abStartMs < 0 表示未启用。 */
    private var abStartMs = -1L
    private var abEndMs = -1L

    /**
     * 定时关闭。用 elapsedRealtime 而不是墙钟：用户改系统时间不该让定时器跳变。
     * sleepStopAtUnitEnd 为 true 时忽略 sleepAtMs，只在整课播完时停。
     */
    private var sleepAtMs = 0L
    private var sleepStopAtUnitEnd = false

    /**
     * 末句 endMs 是「起始 + 4s」兜底算的（解析 LRC 时时长还没就绪）。
     * 等 ExoPlayer 拿到真实时长后要回填，否则末句会在音频结束前被提前判成句尾。
     */
    private var lastSegEndFallback = false

    /**
     * 本课是否已经记过「听完」。逐句暂停/循环模式下末句判定每 200ms 都会命中，
     * 而 store 的 mutate 会同步落盘，必须只写一次。
     */
    private var lessonFinished = false

    /** 关键状态诊断：进 logcat 和 RemoteLog，供用户手动上报定位问题。 */
    private fun trace(msg: String) = RemoteLog.log("Player", msg)

    /**
     * 高频诊断：仅 debug 包记录。release 下播放 ticker、seek/句尾判定等
     * 每秒多次的 trace 直接跳过，避免 CPU、logcat 与磁盘写入增加耗电。
     */
    private inline fun verboseTrace(msg: () -> String) {
        if (BuildConfig.ENABLE_VERBOSE_TRACE) RemoteLog.log("Player", msg())
    }

    private var lastTraceMs = 0L

    /**
     * seek 防抖：currentPosition 在 seekTo 之后不会立刻更新。
     * [seekTargetMs] ≥ 0 表示还在等播放器落位，[seekGuardUntil] 只是超时兜底。
     * [playAfterSeek] 记录落位后是否要自动播放（点句子 / 整课循环回开头）。
     * 落位以 Media3 的 SEEK discontinuity 事件为准，轮询只做容差复核与超时兜底。
     */
    private var seekTargetMs = -1L
    private var seekGuardUntil = 0L
    private var playAfterSeek = false

    /**
     * 点句时若本来在播，先暂停再 seek，落位后恢复播放。
     * 不暂停的话 seek 生效前音频管道里已缓冲的旧位置会继续出声，
     * 表现为“从上一句尾巴开始”，且随缓冲/调度时好时坏。
     */
    private var resumeAfterSeek = false

    /** 本次 seek 的发起时刻（elapsedRealtime），用于诊断「从上一句尾巴开始」。 */
    private var seekStartedAt = 0L

    /** 放弃尚未落位的 seek（切课 / 重建时间轴等），不执行待播放动作。 */
    private fun resetSeekPending() {
        seekTargetMs = -1L
        seekGuardUntil = 0L
        playAfterSeek = false
        resumeAfterSeek = false
        seekStartedAt = 0L
    }

    /** seek 已落位（事件确认或超时兜底）：清 pending 并执行延后的 play。 */
    private fun settleSeek() {
        if (seekTargetMs < 0L) return
        val shouldPlay = playAfterSeek || resumeAfterSeek
        val landed = player?.currentPosition ?: -1L
        val target = seekTargetMs
        val costMs = if (seekStartedAt > 0L) {
            SystemClock.elapsedRealtime() - seekStartedAt
        } else {
            -1L
        }
        resetSeekPending()
        verboseTrace {
            "seekSettled target=$target pos=$landed delta=${landed - target} " +
                "cost=${costMs}ms playAfter=$shouldPlay route=${audioRoute()}"
        }
        // 音频已结束时，旧的 playAfterSeek 不能再把这一课从旧位置拉起来。
        if (shouldResumeAfterSeek(shouldPlay, player?.playbackState ?: Player.STATE_IDLE)) {
            player?.play()
        }
    }

    /** 正在播放的课程 id：缓存键与完成记录都以它为准，切课后不会串味。 */
    private var playingCourseId: String = ""
    private var timelineRequest: TimelineRequest? = null
    private var timelineGeneration = 0L

    private fun isCurrentTimeline(request: TimelineRequest, generation: Long): Boolean =
        timelineGeneration == generation && timelineRequest == request

    private var queue: List<QueueItem> = emptyList()
    private var queuePos = -1
    private var queueLabel = ""
    private var fallbackUsed = false

    /** 进度归属：learn 或 pl:<播单id>；播单播放不回写全局学习进度。 */
    private var playScope: String = "learn"
    private var playScopeLabel: String = "今日学习"
    /** 队列里播不了的下标与原因；保留在队列里置灰，不参与自动推进。 */
    private val invalidItems = mutableMapOf<Int, String>()
    /** 加载超时被跳过的下标，UI 标「稍后重试」。 */
    private val retryItems = mutableSetOf<Int>()
    private var stallCount = 0
    private var loadStartedAtMs = 0L
    /** 用户手动点某一条时不自动跳，只给「重试 / 跳过」。 */
    private var manualLoad = true

    private var lastTickMs = 0L
    private var pendingMs = 0L

    /** 「没有字幕所以按切课处理」只提示一次，别每次按键都弹。 */
    private var warnedNoSubtitle = false

    override fun onCreate() {
        super.onCreate()
        AppGraph.init(this)
        // 空课程包是合法状态（用户可以删光内置课程），首页与教材库都有空态引导
        restoreQueue() // 只恢复列表与位置，不自动起播

        // 起播阈值默认要攒 2.5s 音频才出声，弱网下会明显「点了没反应」；
        // 降到 0.5s，起播更快，断流后再起播也只等 1s。
        val loadControl = DefaultLoadControl.Builder()
            .setBufferDurationsMs(15_000, 60_000, 500, 1_000)
            .build()

        val p = ExoPlayer.Builder(this)
            .setAudioAttributes(
                AudioAttributes.Builder()
                    .setContentType(C.AUDIO_CONTENT_TYPE_SPEECH)
                    .setUsage(C.USAGE_MEDIA)
                    .build(),
                true
            )
            .setLoadControl(loadControl)
            .setHandleAudioBecomingNoisy(false) // 由自有广播按设置决定，便于开关
            .build()
        p.addListener(playerListener)
        player = p
        p.setPlaybackSpeed(store.state.value.settings.speed)

        val pi = PendingIntent.getActivity(
            this, 0,
            Intent(this, MainActivity::class.java).addFlags(Intent.FLAG_ACTIVITY_SINGLE_TOP),
            PendingIntent.FLAG_IMMUTABLE or PendingIntent.FLAG_UPDATE_CURRENT
        )
        routingPlayer = RoutingPlayer(p, { skipByMediaKey(true) }, { skipByMediaKey(false) })
        mediaSession = MediaSession.Builder(this, routingPlayer!!)
            .setCallback(SessionCallback())
            .setSessionActivity(pi)
            .build()

        installNotificationPrivacy()
        registerNoisyReceiver()
        getSystemService(AudioManager::class.java)
            ?.registerAudioDeviceCallback(audioDeviceCallback, handler)
        handler.post(ticker)
        PlayerApi.attach(this)
    }

    override fun onGetSession(controllerInfo: MediaSession.ControllerInfo): MediaSession? = mediaSession

    override fun onTaskRemoved(rootIntent: Intent?) {
        flushPending()
        player?.pause()
        stopSelf()
    }

    override fun onDestroy() {
        flushPending()
        PlayerApi.detach(this)
        handler.removeCallbacks(ticker)
        noisyReceiver?.let { runCatching { unregisterReceiver(it) } }
        getSystemService(AudioManager::class.java)
            ?.unregisterAudioDeviceCallback(audioDeviceCallback)
        loadJob?.cancel()
        scope.cancel()
        mediaSession?.release()
        player?.release()
        mediaSession = null
        player = null
        super.onDestroy()
    }

    // ---------- 播放控制（UI 直接调用，同一进程） ----------

    fun playUnit(unitId: String, seg: Int = 0, autoPlay: Boolean = true) {
        val u = CourseHolder.unit(unitId) ?: return
        startPlayback(u, CourseHolder.trackOf(u, store.state.value.settings.variant), seg, autoPlay, true)
    }

    /**
     * 跨课程起播：若目标课程不是当前课程，先切换课程包再播放。
     * 学习计划与收藏都可能来自别的课程，统一走这里。
     */
    fun playFrom(courseId: String, unitId: String, seg: Int = 0, autoPlay: Boolean = true): Boolean {
        val cid = courseId.ifBlank { CourseHolder.course.id }
        if (cid != CourseHolder.course.id && !AppGraph.registry.activate(cid)) {
            PlaybackBus.patch { it.copy(error = "课程包「$cid」不在本机") }
            return false
        }
        val u = CourseHolder.unit(unitId) ?: run {
            PlaybackBus.patch { it.copy(error = "这一课不在当前课程包里") }
            return false
        }
        // 手动点播脱离了原队列，避免「下一课」又跳回旧播单；进度回到 learn。
        if (queue.isNotEmpty()) clearQueue()
        playScope = "learn"
        playScopeLabel = "继续学习"
        startPlayback(u, CourseHolder.trackOf(u, store.state.value.settings.variant), seg, autoPlay, true)
        return true
    }

    /** 先起播、字幕异步补齐：资源站偶发超时也不会让播放器卡在加载字幕上。 */
    private fun startPlayback(
        u: CourseUnit,
        t: AudioTrack,
        seg: Int,
        autoPlay: Boolean,
        allowFallback: Boolean
    ) {
        val generation = ++timelineGeneration
        resetSeekPending() // 切课 / 换轨时旧课未落位的 seek 不能带到这里
        loadStartedAtMs = SystemClock.elapsedRealtime()
        if (t.url.isBlank()) {
            handleLoadFailure("没有可用音频")
            return
        }
        unit = u
        track = t
        val pack = t.selectedPack(store.state.value.settings.subtitleId)
        if (pack != null && store.state.value.settings.subtitleId != pack.id) {
            store.setSettings(store.state.value.settings.copy(subtitleId = pack.id))
        }
        currentSeg = seg.coerceAtLeast(0)
        segRepeat = 0
        // 换课 / 换音轨后旧的 A-B 区间没有意义；emit 会重置 error，提示要在 emit 后补。
        val abWasOn = abStartMs >= 0L
        if (abWasOn) clearAbRange()
        baseSegments = emptyList()
        segments = emptyList()
        chapters = emptyList()
        lastSegEndFallback = false
        lessonFinished = false
        fallbackUsed = !allowFallback
        warnedNoSubtitle = false
        playingCourseId = CourseHolder.course.id
        // 同步取快照：协程真正开跑前课程可能已被切走，那时再读会拼错音频地址
        val pkg = CourseHolder.course
        val request = TimelineRequest(pkg.id, u.id, t.variant, pack?.id.orEmpty())
        timelineRequest = request

        PlaybackBus.emit(
            PlayState(
                unitId = u.id,
                courseId = playingCourseId,
                unitIndex = u.index,
                unitTitle = u.title,
                trackLabel = t.label,
                currentSeg = currentSeg,
                buffering = true,
                // 课程包里没有任何字幕包 = 本来就没有时间轴，不是加载失败
                subtitles = if (pack == null) false else null,
                playScope = playScope,
                playScopeLabel = playScopeLabel,
                boundary = null
            )
        )
        if (abWasOn) PlaybackBus.patch { it.copy(error = "A-B 区间已清除") }

        loadJob?.cancel()
        loadJob = scope.launch {
            // 外链课程包直接用绝对 URL；离线课程包把相对路径解析到包内目录
            val audioUrl = pkg.absolute(t.url)
            val lrcUrl = pkg.absolute(pack?.file ?: t.lrc)
            val lrcCacheKey = lrcKey(t, pack)
            val cid = pkg.id
            val local = cache.cachedAudio(cid, u.id, t.variant, t.extension())
            val uri = if (local != null) Uri.fromFile(local).toString() else audioUrl
            val item = MediaItem.Builder()
                .setUri(uri)
                .setMediaId(u.id)
                .setMimeType(t.mime.takeIf { it.isNotBlank() })
                .setMediaMetadata(buildMetadata())
                .build()

            player?.setMediaItem(item, 0L)
            player?.setPlaybackSpeed(store.state.value.settings.speed)
            player?.prepare()
            if (autoPlay) player?.play()
            PlaybackBus.patch { it.copy(buffering = false, cached = local != null, error = null) }
            // 起播即记入最近播放；cid/u.id 在这里已确定，覆盖手动点播和队列自动推进。
            store.touchHistory(cid, u.id)
            writeProgress(u.id, currentSeg, cid)

            launch {
                if (lrcUrl.isBlank()) {
                    // 课程包未提供时间轴：直接进入整课模式，不联网、不报「字幕不可用」
                    baseSegments = emptyList()
                    segments = emptyList()
                    PlaybackBus.patch {
                        it.copy(segments = emptyList(), chapters = emptyList(), subtitles = false, error = null)
                    }
                    return@launch
                }
                val lrc = cache.ensureLrc(lrcUrl, cid, u.id, lrcCacheKey)
                if (!isCurrentTimeline(request, generation)) return@launch
                // 时长通常这时还没就绪（C.TIME_UNSET），末句 endMs 先按 4s 兜底，
                // 等 ticker 拿到真实时长后再回填。
                val knownDur = player?.duration?.takeIf { it > 0L } ?: 0L
                val parsed = LrcParser.parse(lrc.orEmpty(), knownDur)
                lastSegEndFallback = knownDur <= 0L && parsed.isNotEmpty()
                chapters = Chaptering.build(parsed, pack?.segmentation)
                trace(
                    "lrcLoaded lrcLen=${lrc?.length ?: -1} segs=${parsed.size} " +
                        "chapters=${chapters.size} pack=${pack?.id ?: "none"} " +
                        "dur=${if (knownDur > 0L) knownDur else "unknown"} " +
                        "pkg=${pkg.id} url=$lrcUrl"
                )
                baseSegments = parsed
                val shifted = LrcParser.shift(parsed, subtitleOffsetMs())
                segments = shifted
                val target = shifted.getOrNull(currentSeg)?.startMs
                PlaybackBus.patch {
                    it.copy(
                        segments = shifted,
                        chapters = chapters,
                        // 下载失败是「未知」，不能谎称课程包没有时间轴
                        subtitles = if (lrc == null) null else parsed.isNotEmpty(),
                        error = if (lrc == null) "字幕暂不可用，仍可整课播放" else null
                    )
                }
                // replaceMediaItem 的位置补偿必须发生在 seek 之前，否则会覆盖目标位置
                publishMetadata(force = true)
                if (target != null && (currentSeg > 0 || (player?.currentPosition ?: 0L) < 800L)) {
                    seekSafe(target)
                }
            }

            launch {
                val f = cache.ensureAudio(audioUrl, cid, u.id, t.variant, t.extension())
                if (f != null && unit?.id == u.id) PlaybackBus.patch { it.copy(cached = true) }
            }
        }
    }

    /** 当前字幕偏移（毫秒）；正数 = 字幕延后出现。 */
    private fun subtitleOffsetMs(): Long = store.state.value.settings.subtitleOffsetMs.toLong()

    /**
     * 换字幕包 / 字幕文件更新后统一重建时间轴：原始时间轴存档，
     * 偏移后的视图交给句尾判定与 UI，句子指针按当前播放位置重新落位。
     */
    private fun useTimeline(parsed: List<Segment>, positionMs: Long, segmentation: Segmentation?) {
        baseSegments = parsed
        segments = LrcParser.shift(parsed, subtitleOffsetMs())
        chapters = Chaptering.build(parsed, segmentation)
        currentSeg = if (segments.isEmpty()) 0 else LrcParser.segmentAt(segments, positionMs)
        segRepeat = 0
        resetSeekPending()
        PlaybackBus.patch {
            it.copy(segments = segments, chapters = chapters,
                currentSeg = currentSeg, subtitles = parsed.isNotEmpty())
        }
        publishMetadata()
    }

    /**
     * 调节字幕偏移，精度 50ms：正数 = 字幕延后，负数 = 提前。
     * 立即生效（不打断播放、不 seek），并写进设置供下次启动沿用。
     */
    fun setSubtitleOffset(ms: Int) {
        val value = SubtitleOffset.clamp(ms)
        val s = store.state.value.settings
        // 设置页可能已经先把值落盘（服务未创建时也要立刻看到反馈），
        // 所以不能因为「值没变」就返回，时间轴仍要按当前值重建一次。
        if (s.subtitleOffsetMs != value) store.setSettings(s.copy(subtitleOffsetMs = value))
        if (baseSegments.isEmpty()) {
            trace("subtitleOffset=$value (no timeline)")
            return
        }
        val pos = player?.currentPosition ?: 0L
        val prevSeg = currentSeg
        segments = LrcParser.shift(baseSegments, value.toLong())
        currentSeg = LrcParser.segmentAt(segments, pos)
        segRepeat = 0
        PlaybackBus.patch { it.copy(segments = segments, currentSeg = currentSeg) }
        // 只有当前句真的换了才刷元数据：replaceMediaItem 有位置补偿开销，连点会卡
        if (currentSeg != prevSeg) publishMetadata()
        trace("subtitleOffset=$value seg=$currentSeg pos=$pos")
    }

    /** 按 ±1 步（0.05s）微调字幕偏移，供播放页 / 设置页的加减按钮调用。 */
    fun nudgeSubtitleOffset(steps: Int) =
        setSubtitleOffset(store.state.value.settings.subtitleOffsetMs + steps * SubtitleOffset.STEP_MS)

    private fun chapterAt(seg: Int): Chapter? =
        chapters.firstOrNull { it.contains(seg) }

    /** 章节循环回到本章第一句：句子指针要跟着回退，否则字幕会滞后一拍。 */
    private fun loopChapterBack(chapterStart: Int, startMs: Long) {
        currentSeg = chapterStart
        publishMetadata(force = true)
        seekSafe(startMs)
    }

    /** 章节列表点选：直接跳到该章第一句，不依赖循环模式。 */
    fun jumpToChapter(index: Int) {
        val target = chapters.getOrNull(index) ?: return
        if (segments.isEmpty()) return
        playSegment(target.startSeg)
    }

    /** 多字幕包共用缓存目录，文件名必须带包 id；v1 默认包沿用旧 key 以复用已有缓存。 */
    private fun lrcKey(t: AudioTrack, pack: SubtitlePack?): String =
        if (pack == null || pack.id == AudioTrack.DEFAULT_PACK_ID) t.variant
        else "${t.variant}#${pack.id}"

    /**
     * 统一的跳转入口：先记录目标并挂起 pending，再发出 seek。
     * [playAfterSeek] 的调用方不在 seek 前 play，落位（或超时兜底）后才由 settleSeek 执行。
     * 需要落位后播放、且当前正在出声时，先暂停：seek 生效前旧位置的缓冲声音会继续输出，
     * 点句就会听到“上一句的尾巴”，且延迟随设备/缓冲状态变化，表现为时好时坏。
     */
    private fun seekSafe(positionMs: Long, playAfterSeek: Boolean = false) {
        val p = player ?: return
        val target = positionMs.coerceAtLeast(0L)
        val wasPlaying = p.isPlaying || p.playWhenReady
        if (playAfterSeek && wasPlaying) {
            resumeAfterSeek = true
            p.pause()
        }
        this.playAfterSeek = playAfterSeek
        seekTargetMs = target
        seekStartedAt = SystemClock.elapsedRealtime()
        seekGuardUntil = seekStartedAt + SEEK_GUARD_MS
        verboseTrace {
            "seekSafe target=$target playAfter=$playAfterSeek wasPlaying=$wasPlaying " +
                "pos=${p.currentPosition} seg=$currentSeg offset=${subtitleOffsetMs()} " +
                "route=${audioRoute()} state=${p.playbackState}"
        }
        p.seekTo(target)
    }

    fun playSegment(index: Int) {
        if (segments.isEmpty()) return
        val idx = index.coerceIn(0, segments.size - 1)
        if (shouldExitAbRange(segments[idx].startMs, abStartMs, abEndMs)) {
            clearAbRange(withHint = true)
        }
        trace("playSegment $index -> $idx (segs=${segments.size})")
        currentSeg = idx
        segRepeat = 0
        // replaceMediaItem 会按旧位置补偿；必须在 seek 之前刷新，否则会覆盖目标位置
        publishMetadata(force = true)
        seekSafe(segments[idx].startMs, playAfterSeek = true)
        unit?.id?.let { writeProgress(it, idx, playingCourseId.ifBlank { CourseHolder.course.id }) }
        PlaybackBus.patch { it.copy(currentSeg = idx, isPlaying = true) }
    }

    /** 无 LRC 时间轴的课程按「课」切换，避免媒体键与迷你条按了没反应。 */
    fun nextSentence() {
        if (segments.isEmpty()) {
            nextLesson()
            return
        }
        val target = sentenceNavigationTarget(currentSeg, segments.size, next = true)
        if (target != null) {
            playSegment(target)
        } else {
            PlaybackBus.patch { it.copy(error = "已经是最后一句") }
        }
    }

    fun prevSentence() {
        if (segments.isEmpty()) {
            prevLesson()
            return
        }
        // 距句首超过 2 秒时，先回到本句开头（与常见播放器一致）
        val p = player
        val start = segments.getOrNull(currentSeg)?.startMs ?: 0L
        if (p != null && p.currentPosition - start > 2_000L) {
            if (shouldExitAbRange(start, abStartMs, abEndMs)) {
                clearAbRange(withHint = true)
            }
            seekSafe(start)
            PlaybackBus.patch { it.copy(positionMs = start) }
        } else {
            val target = sentenceNavigationTarget(currentSeg, segments.size, next = false)
            if (target != null) {
                playSegment(target)
            } else {
                PlaybackBus.patch { it.copy(error = "已经是第一句") }
            }
        }
    }

    /** 章节循环下，上一句 / 下一句语义改为上一章 / 下一章；首尾循环回绕。 */
    fun nextChapter() {
        if (chapters.isEmpty() || segments.isEmpty()) {
            warnNoTimelineOnce()
            nextLesson()
            return
        }
        val index = chapters.indexOfFirst { it.contains(currentSeg) }.takeIf { it >= 0 } ?: 0
        val target = if (index >= chapters.lastIndex) 0 else index + 1
        if (target == 0 && index >= chapters.lastIndex) {
            PlaybackBus.patch { it.copy(error = "已经是最后一章，回到第一章") }
        }
        playSegment(chapters[target].startSeg)
    }

    fun prevChapter() {
        if (chapters.isEmpty() || segments.isEmpty()) {
            warnNoTimelineOnce()
            prevLesson()
            return
        }
        val index = chapters.indexOfFirst { it.contains(currentSeg) }.takeIf { it >= 0 } ?: 0
        val target = if (index <= 0) chapters.lastIndex else index - 1
        if (target == chapters.lastIndex && index == 0) {
            PlaybackBus.patch { it.copy(error = "已经是第一章，回到最后一章") }
        }
        playSegment(chapters[target].startSeg)
    }

    /** 应用内按钮与媒体键共用的切句 / 切章 / 切课路由。长按传 forceLesson=true、wrapAtEnd=true（末尾回绕）。 */
    fun skipNext(forceLesson: Boolean = false, wrapAtEnd: Boolean = false) {
        if (forceLesson) {
            nextLesson(wrapAtEnd)
            return
        }
        val settings = store.state.value.settings
        if (settings.skipMode == "chapter") {
            nextChapter()
            return
        }
        if (settings.skipMode == "lesson") {
            nextLesson(wrapAtEnd)
            return
        }
        if (segments.isEmpty()) {
            warnNoTimelineOnce()
            nextLesson()
            return
        }
        nextSentence()
    }

    fun skipPrev(forceLesson: Boolean = false) {
        if (forceLesson) {
            prevLesson()
            return
        }
        val settings = store.state.value.settings
        if (settings.skipMode == "chapter") {
            prevChapter()
            return
        }
        if (settings.skipMode == "lesson") {
            prevLesson()
            return
        }
        if (segments.isEmpty()) {
            warnNoTimelineOnce()
            prevLesson()
            return
        }
        prevSentence()
    }

    private fun warnNoTimelineOnce() {
        if (!warnedNoSubtitle) {
            warnedNoSubtitle = true
            PlaybackBus.patch { it.copy(error = "这一课没有字幕时间轴，媒体键已按「切课」处理") }
        }
    }

    fun nextLesson(wrapAtEnd: Boolean = false) = jumpLesson(true, wrapAtEnd)

    fun prevLesson() = jumpLesson(false)

    /** wrapAtEnd 只用于「长按下一曲」：到列表末尾时回到第一条并从开头播放。 */
    private fun jumpLesson(next: Boolean, wrapAtEnd: Boolean = false) {
        val cur = unit ?: return
        if (queue.isNotEmpty()) {
            val target = if (next) queuePos + 1 else queuePos - 1
            if (target !in queue.indices) {
                if (next && wrapAtEnd) {
                    wrapQueueToStart()
                    return
                }
                val edge = if (next) "last" else "first"
                PlaybackBus.patch {
                    it.copy(
                        error = if (next) "已经是队列最后一个" else "已经是队列第一个",
                        // 列表循环本来就会回绕，不显示边界条。
                        boundary = if (store.state.value.settings.loopMode == "queue") null else edge
                    )
                }
                return
            }
            playQueueAt(target)
            return
        }
        // 用「正在播放的那门课」取上下课，避免切课后媒体键跳到别的课程
        val cid = playingCourseId.ifBlank { CourseHolder.course.id }
        val pkg = AppGraph.registry.get(cid) ?: CourseHolder.course
        val target = if (next) {
            pkg.units.filter { it.index > cur.index }.minByOrNull { it.index }
        } else {
            pkg.units.filter { it.index < cur.index }.maxByOrNull { it.index }
        }
        if (target != null) {
            if (pkg.id != CourseHolder.course.id) AppGraph.registry.activate(pkg.id)
            playUnit(target.id, 0)
        } else {
            if (next && wrapAtEnd) {
                val first = pkg.units.minByOrNull { it.index }
                if (first != null) {
                    if (pkg.id != CourseHolder.course.id) AppGraph.registry.activate(pkg.id)
                    playUnit(first.id, 0)
                    PlaybackBus.patch { it.copy(boundary = null) }
                    return
                }
            }
            val edge = if (next) "last" else "first"
            PlaybackBus.patch {
                it.copy(
                    error = if (next) "已经是最后一课" else "已经是第一课",
                    boundary = if (store.state.value.settings.loopMode == "queue") null else edge
                )
            }
        }
    }

    fun toggle() {
        val p = player ?: return
        if (p.isPlaying) p.pause() else p.play()
    }

    fun pause() {
        flushPending()
        player?.pause()
    }

    fun resume() = player?.play()

    fun seekTo(ms: Long) {
        val target = ms.coerceAtLeast(0)
        if (shouldExitAbRange(target, abStartMs, abEndMs)) {
            clearAbRange(withHint = true)
        }
        seekSafe(target)
        // 拖进度条时同步当前句，并立刻落盘：否则播完推进 / 下一次续播会读回跳转前的句子。
        if (segments.isNotEmpty()) {
            currentSeg = LrcParser.segmentAt(segments, target)
            segRepeat = 0
            unit?.id?.let {
                writeProgress(it, currentSeg, playingCourseId.ifBlank { CourseHolder.course.id })
            }
            PlaybackBus.patch { it.copy(currentSeg = currentSeg, positionMs = target) }
        }
    }

    // ---------- 队列：失效标记 / scope / 落盘 ----------

    private fun resetQueueDiagnostics() {
        invalidItems.clear()
        retryItems.clear()
        stallCount = 0
        loadStartedAtMs = 0L
    }

    /** 确定性失效的三种原因；不确定（网络差）走超时，不在这里判。 */
    private fun queueInvalidReason(ref: Ref): String? {
        val cid = ref.courseId.ifBlank { CourseHolder.course.id }
        val pkg = AppGraph.registry.get(cid) ?: return "课程已移除"
        val u = pkg.units.firstOrNull { it.id == ref.unitId } ?: return "课程包里没有这一课"
        if (CourseHolder.trackOf(u, store.state.value.settings.variant).url.isBlank()) return "没有可用音频"
        return null
    }

    private fun refreshInvalidItems() {
        invalidItems.clear()
        queue.forEachIndexed { i, item ->
            queueInvalidReason(item.ref)?.let { invalidItems[i] = it }
        }
    }

    private fun firstValidIndex(from: Int): Int? {
        val valid = queue.indices.filterNot(invalidItems::containsKey)
        return valid.firstOrNull { it >= from } ?: valid.firstOrNull()
    }

    private fun queueItemTitle(index: Int): String {
        val ref = queue.getOrNull(index)?.ref ?: return "这一课"
        val cid = ref.courseId.ifBlank { CourseHolder.course.id }
        return AppGraph.registry.get(cid)?.units?.firstOrNull { it.id == ref.unitId }?.title ?: "这一课"
    }

    fun setQueue(
        refs: List<Ref>,
        startIndex: Int = 0,
        label: String = "播单",
        scope: String = "learn"
    ) {
        playScope = scope
        playScopeLabel = if (scope == "learn") "今日学习" else "播单「$label」"
        resetQueueDiagnostics()
        // 失效项保留在队列里置灰，只是不参与自动推进。
        queue = refs.map { QueueItem(it) }
        queueLabel = label
        queuePos = -1
        refreshInvalidItems()
        if (invalidItems.size == queue.size) {
            publishQueue()
            PlaybackBus.patch {
                it.copy(error = "「$label」里的内容都不可用了，重新导入课程或重加条目")
            }
            return
        }
        // 播单 / 教材列表点「播放」：从上次在该列表播到的那一条续播（句级位置由
        // resolveStartSeg 叠加）。单条队列（点具体某课）或 learn 入口不在此列——
        // 前者是「就播这一课」的明确意图，后者走全局 learn 锚点。
        val resume = if (scope.startsWith("pl:") && refs.size > 1) {
            resolveResumeIndex(refs, store.playlistLastRef(scope), startIndex)
        } else {
            startIndex
        }
        val start = firstValidIndex(resume.coerceAtLeast(0)) ?: return
        playQueueAt(start)
    }

    /** 今日计划：跨课程顺序连播，播完一项自动记一次复习。 */
    /**
     * 今日计划入口：已经在播同一份计划时只落盘当前进度并清掉边界提示，
     * 不重建队列、不重新起播，避免「播放到一半点卡片却从上一句开始」。
     */
    fun ensurePlanQueue(tasks: List<PlanTask>, startIndex: Int = 0) {
        val refs = tasks.map { Ref(it.unitId, -1, it.courseId) }
        val stages = tasks.map { it.stage }
        val sameQueue = queue.isNotEmpty() &&
            queueLabel == "今日计划" &&
            playScope == "learn" &&
            queue.map { it.ref } == refs &&
            queue.map { it.planStage ?: -1 } == stages
        // 正在播的就是卡片说的这一条：只落盘当前进度，不重建队列、不重新起播，
        // 避免「播放到一半点卡片却从上一句开始」。其余情况一律按卡片给的起点重播。
        if (sameQueue && queuePos == startIndex && player?.isPlaying == true) {
            flushPending()
            PlaybackBus.patch { it.copy(boundary = null, error = null) }
            return
        }
        setPlanQueue(tasks, startIndex)
    }

    fun setPlanQueue(tasks: List<PlanTask>, startIndex: Int = 0) {
        // 重建队列前先落盘当前句，否则续播会退回上次 flush 的那一句。
        flushPending()
        resetQueueDiagnostics()
        queue = tasks.map { QueueItem(Ref(it.unitId, -1, it.courseId), it.stage) }
        queueLabel = "今日计划"
        playScope = "learn"
        playScopeLabel = "今日学习"
        queuePos = -1
        refreshInvalidItems()
        val start = firstValidIndex(startIndex.coerceAtLeast(0))
        if (start == null) {
            publishQueue()
            PlaybackBus.patch { it.copy(error = "今天计划里的内容都不可用了，建议重新制定计划") }
            return
        }
        playQueueAt(start)
    }

    /**
     * 单条计划任务起播（计划页点某一项，含积压项）。
     * 必须走 planStage 队列：走 playFrom 的话 stage 丢了，听完不会记完成。
     */
    fun playPlanTask(task: PlanTask) {
        resetQueueDiagnostics()
        queue = listOf(QueueItem(Ref(task.unitId, -1, task.courseId), task.stage))
        queueLabel = "计划任务"
        playScope = "learn"
        playScopeLabel = "今日学习"
        queuePos = -1
        refreshInvalidItems()
        if (invalidItems.containsKey(0)) {
            publishQueue()
            PlaybackBus.patch { it.copy(error = invalidItems[0]) }
            return
        }
        playQueueAt(0, manual = true)
    }

    /** 播放页「播放列表」点某项时用；点当前项等于从头重播，越界忽略。 */
    fun playQueueIndex(index: Int) = playQueueAt(index, manual = true)

    /** 播放列表里「移出」：只影响这次队列，不删播单 / 计划里的内容。 */
    fun removeFromQueue(index: Int) {
        if (index !in queue.indices) return
        val wasCurrent = index == queuePos
        val keptPos = when {
            index > queuePos -> queuePos
            index < queuePos -> queuePos - 1
            else -> -1
        }
        queue = queue.filterIndexed { i, _ -> i != index }
        queuePos = keptPos.coerceIn(-1, queue.lastIndex)
        refreshInvalidItems()
        retryItems.clear()
        publishQueue()
        if (queue.isEmpty()) {
            PlaybackBus.patch { it.copy(error = "队列已清空") }
        } else if (wasCurrent) {
            playQueueAt(queuePos.coerceAtLeast(0))
        }
    }

    private fun playQueueAt(index: Int, manual: Boolean = false, forceStart: Boolean = false) {
        val item = queue.getOrNull(index) ?: return
        manualLoad = manual
        val cid = item.ref.courseId.ifBlank { CourseHolder.course.id }
        val reason = queueInvalidReason(item.ref)
        if (reason != null) {
            invalidItems[index] = reason
            publishQueue()
            if (manual) {
                PlaybackBus.patch { it.copy(error = reason) }
            } else {
                advanceToNextValid(index)
            }
            return
        }
        val pkg = AppGraph.registry.get(cid) ?: return
        val u = pkg.units.first { it.id == item.ref.unitId }
        // 校验通过后才改队列位置并发布，避免「显示已切、实际没切」
        if (cid != CourseHolder.course.id) CourseHolder.use(pkg)
        queuePos = index
        retryItems -= index
        // 记住这个列表播到了哪一条：下次从列表点播放时据此续播，而不是回到第一条。
        // 自动推进、手动点队列项都会经过这里，游标准确跟随当前播放项；learn/计划不入。
        if (playScope.startsWith("pl:")) {
            store.setPlaylistLastRef(playScope, cid, item.ref.unitId)
        }
        publishQueue()
        PlaybackBus.patch { it.copy(boundary = null) }
        val st = store.state.value
        val restartAfterFinish = forceStart || shouldRestartFromBeginning(
            lessonFinished = lessonFinished,
            finishedCourseId = playingCourseId,
            finishedUnitId = unit?.id,
            courseId = cid,
            unitId = item.ref.unitId
        )
        val seg = if (restartAfterFinish) {
            0
        } else {
            resolveStartSeg(
                ref = item.ref,
                scope = playScope,
                learnCourseId = st.lastCourseId,
                learnUnitId = st.lastUnitId,
                learnSeg = st.lastSeg,
                playlistSeg = if (playScope.startsWith("pl:")) {
                    store.playlistProgress(playScope, cid, item.ref.unitId)
                } else 0
            )
        }
        startPlayback(u, CourseHolder.trackOf(u, st.settings.variant), seg, true, true)
    }

    /** 自动推进：跳过失效项与当前失败项，找不到可播的就停下。 */
    private fun advanceToNextValid(after: Int) {
        val next = (after + 1 until queue.size).firstOrNull { !invalidItems.containsKey(it) }
        if (next == null) {
            PlaybackBus.patch {
                it.copy(isPlaying = false, buffering = false, error = "队列里没有更多可播放的内容")
            }
            return
        }
        playQueueAt(next)
    }

    /**
     * 加载失败 / 超时：手动点播只报错给「重试 / 跳过」；自动推进才计入连续失败并跳下一条。
     */
    private fun handleLoadFailure(message: String) {
        loadStartedAtMs = 0L
        val idx = queuePos
        if (manualLoad || idx !in queue.indices) {
            PlaybackBus.patch { it.copy(isPlaying = false, buffering = false, error = message) }
            return
        }
        retryItems += idx
        publishQueue()
        stallCount++
        if (stallCount >= LOAD_STALL_LIMIT) {
            stallCount = 0
            PlaybackBus.patch {
                it.copy(
                    isPlaying = false,
                    buffering = false,
                    error = "连续 3 条都加载不出来，已停在「${queueItemTitle(idx)}」。先确认网络或把这几课缓存下来。"
                )
            }
            return
        }
        advanceToNextValid(idx)
    }

    /** 当前的毫秒位置；播放器还没起来时为 null（表示「位置未知」，不覆盖已有进度）。 */
    private fun playerPositionMs(): Long? =
        player?.currentPosition?.takeIf { it >= 0L }

    /** 进度写入按 scope 分流：播单播放绝不污染 learn。 */
    private fun writeProgress(
        unitId: String,
        seg: Int,
        courseId: String,
        posMs: Long? = playerPositionMs()
    ) {
        if (unitId.isBlank()) return
        if (playScope == "learn") {
            store.setLast(unitId, seg, courseId, posMs)
        } else {
            store.setPlaylistProgress(playScope, courseId, unitId, seg)
        }
    }

    /** 暂停 / 退出 / 进程死亡前把不足 10 秒的时长与进度落盘。 */
    private fun flushPending() {
        if (pendingMs <= 0L) return
        val seconds = pendingMs / 1000L
        if (seconds > 0L) store.addSeconds(seconds)
        unit?.id?.let { writeProgress(it, currentSeg, playingCourseId.ifBlank { CourseHolder.course.id }) }
        pendingMs = 0L
        lastTickMs = 0L
    }

    fun clearQueue() {
        queue = emptyList()
        queuePos = -1
        queueLabel = ""
        playScope = "learn"
        playScopeLabel = "今日学习"
        resetQueueDiagnostics()
        store.clearQueueState()
        publishQueue()
    }

    private fun publishQueue() {
        store.saveQueue(
            queue.map { it.ref },
            queue.map { it.planStage ?: -1 },
            queuePos,
            queueLabel,
            playScope
        )
        PlaybackBus.emitQueue(
            QueueState(
                refs = queue.map { it.ref },
                position = queuePos,
                label = queueLabel,
                stages = queue.map { it.planStage ?: -1 },
                invalid = invalidItems.toMap(),
                retry = retryItems.toSet()
            )
        )
        PlaybackBus.patch { it.copy(playScope = playScope, playScopeLabel = playScopeLabel) }
    }

    /** 进程重启后恢复列表与位置，不自动起播。 */
    private fun restoreQueue() {
        val st = store.state.value
        if (st.queueRefs.isEmpty()) return
        queue = st.queueRefs.mapIndexed { i, r -> QueueItem(r, st.queueStages.getOrNull(i) ?: -1) }
        queueLabel = st.queueLabel
        queuePos = st.queuePos.takeIf { it in queue.indices } ?: -1
        playScope = st.queueScope.ifBlank { "learn" }
        playScopeLabel = if (playScope == "learn") "今日学习" else "播单「$queueLabel」"
        resetQueueDiagnostics()
        refreshInvalidItems()
        publishQueue()
    }

    /** 边界条上的「回到第一条」；列表循环档 UI 不显示这个按钮。 */
    fun restartQueue() {
        val first = firstValidIndex(0) ?: run {
            PlaybackBus.patch { it.copy(error = "队列里没有可播放的内容") }
            return
        }
        playQueueAt(first)
    }

    /** 长按下一曲到列表末尾时的回绕：回到第一条并从开头播放。 */
    private fun wrapQueueToStart() {
        val first = firstValidIndex(0) ?: run {
            PlaybackBus.patch { it.copy(error = "队列里没有可播放的内容") }
            return
        }
        playQueueAt(first, forceStart = true)
    }

    /** 加载条上的「重试」：手动重播当前条，不自动跳。 */
    fun retryCurrent() {
        if (queuePos in queue.indices) {
            playQueueAt(queuePos, manual = true)
            return
        }
        val u = unit ?: return
        val t = track ?: return
        manualLoad = true
        startPlayback(u, t, currentSeg, true, true)
    }

    /** 没有队列时的「回到第一课」：回到当前课程的起点，按 learn 记进度。 */
    fun restartCourse() {
        val cid = playingCourseId.ifBlank { CourseHolder.course.id }
        val pkg = AppGraph.registry.get(cid) ?: return
        val first = pkg.units.minByOrNull { it.index } ?: return
        if (pkg.id != CourseHolder.course.id) AppGraph.registry.activate(pkg.id)
        if (queue.isNotEmpty()) clearQueue()
        playScope = "learn"
        playScopeLabel = "继续学习"
        playUnit(first.id, 0)
    }

    /**
     * 无显式队列时播完一课后的顺序推进；最后一课默认给边界提示，
     * 列表循环（wrapToFirst=true）则回绕到第一课。
     */
    private fun playNextLessonOnEnd(wrapToFirst: Boolean = false) {
        val cur = unit ?: return
        val cid = playingCourseId.ifBlank { CourseHolder.course.id }
        val pkg = AppGraph.registry.get(cid) ?: CourseHolder.course
        val next = pkg.units.filter { it.index > cur.index }.minByOrNull { it.index }
            ?: if (wrapToFirst) pkg.units.minByOrNull { it.index } else null
        if (next == null) {
            player?.pause()
            PlaybackBus.patch {
                it.copy(
                    isPlaying = false,
                    error = "已经是最后一课",
                    boundary = if (store.state.value.settings.loopMode == "queue") null else "last"
                )
            }
            return
        }
        if (pkg.id != CourseHolder.course.id) AppGraph.registry.activate(pkg.id)
        playScope = "learn"
        playScopeLabel = "继续学习"
        playUnit(next.id, 0)
    }

    /** 切换课程时彻底清空旧课播放态，避免迷你条还显示上一门课。 */
    fun stopPlayback() {
        flushPending()
        player?.pause()
        player?.stop()
        resetSeekPending()
        unit = null
        track = null
        baseSegments = emptyList()
        segments = emptyList()
        chapters = emptyList()
        currentSeg = 0
        queue = emptyList()
        queuePos = -1
        queueLabel = ""
        playScope = "learn"
        playScopeLabel = "今日学习"
        resetQueueDiagnostics()
        fallbackUsed = false
        playingCourseId = ""
        store.clearQueueState()
        PlaybackBus.emit(PlayState())
        publishQueue()
    }

    fun setSpeed(value: Float) {
        val v = value.coerceIn(0.25f, 3.0f)
        store.setSettings(store.state.value.settings.copy(speed = v))
        player?.setPlaybackSpeed(v)
    }

    fun setLoopMode(mode: String) {
        trace("setLoopMode=$mode")
        val cur = store.state.value.settings
        store.setSettings(
            cur.copy(
                loopMode = mode,
                // 单句 / 章节 / 单曲循环与「逐句模式自动暂停」互斥
                sentenceMode = if (mode == "sentence" || mode == "chapter" || mode == "lesson") {
                    false
                } else cur.sentenceMode
            )
        )
    }

    fun setSentenceMode(on: Boolean) {
        trace("setSentenceMode=$on")
        val cur = store.state.value.settings
        store.setSettings(
            cur.copy(
                sentenceMode = on,
                loopMode = if (on && (cur.loopMode == "sentence" ||
                        cur.loopMode == "chapter" || cur.loopMode == "lesson")) {
                    "off"
                } else cur.loopMode
            )
        )
    }

    /** 单句循环时每句读几遍；0 = 不限（一直重复本句）。 */
    fun setSentenceRepeat(times: Int) {
        trace("setSentenceRepeat=$times")
        store.setSettings(
            store.state.value.settings.copy(sentenceRepeat = times.coerceIn(0, 20))
        )
        segRepeat = 0
    }

    // ---------- A-B 复读 / 定时关闭 ----------

    /** 设定 A-B 区间：播到 B 点自动回 A 点。传负值等于清除。 */
    fun setAbRange(startMs: Long, endMs: Long) {
        if (startMs < 0L || endMs <= startMs) {
            clearAbRange()
            return
        }
        val a = startMs.coerceAtLeast(0L)
        val b = endMs.coerceAtLeast(a + 300L)
        abStartMs = a
        abEndMs = b
        trace("abRange $a-$b")
        PlaybackBus.patch { it.copy(abStartMs = a, abEndMs = b) }
        val p = player ?: return
        if (p.currentPosition < a || p.currentPosition >= b) seekSafe(a)
    }

    /**
     * [withHint] 用于切句 / 切章 / 切课 / 拖出区间等自动清除场景，避免静默消失。
     * UI 主动点「退出」时由界面自己 toast，这里不重复提示。
     */
    fun clearAbRange(withHint: Boolean = false) {
        val wasOn = abStartMs >= 0L
        abStartMs = -1L
        abEndMs = -1L
        PlaybackBus.patch {
            it.copy(
                abStartMs = -1L,
                abEndMs = -1L,
                error = if (withHint && wasOn) "A-B 区间已清除" else it.error
            )
        }
    }

    /** 定时关闭：minutes <= 0 关闭；否则 minutes 分钟后暂停。 */
    fun setSleepMinutes(minutes: Int) {
        sleepStopAtUnitEnd = false
        sleepAtMs = if (minutes <= 0) 0L
        else SystemClock.elapsedRealtime() + minutes * 60_000L
        trace("sleep minutes=$minutes")
        publishSleep()
    }

    /** 定时关闭：本课播完就停。 */
    fun setSleepAtUnitEnd() {
        sleepAtMs = 0L
        sleepStopAtUnitEnd = true
        trace("sleep atUnitEnd")
        publishSleep()
    }

    fun clearSleep() {
        sleepAtMs = 0L
        sleepStopAtUnitEnd = false
        trace("sleep cleared")
        publishSleep()
    }

    private fun publishSleep() {
        val remain = if (sleepAtMs > 0L) {
            (sleepAtMs - SystemClock.elapsedRealtime()).coerceAtLeast(0L)
        } else {
            0L
        }
        PlaybackBus.patch {
            it.copy(sleepRemainMs = remain, sleepAtUnitEnd = sleepStopAtUnitEnd)
        }
    }

    /** 切换音轨（新版 / 1985），保持当前句位置重新起播。 */
    fun setVariant(variant: String) {
        if (variant.isBlank()) return
        store.setSettings(store.state.value.settings.copy(variant = variant))
        val u = unit ?: return
        val t = CourseHolder.trackOf(u, variant)
        startPlayback(u, t, currentSeg, true, true)
    }

    fun refreshMetadata() = publishMetadata()

    /**
     * 字幕文件被更新后原地重读时间轴：保持播放位置与音频不变。
     * 先读刚写入的缓存，缓存被清（本地包 zip 同步）时再从包内文件取。
     */
    fun reloadSubtitles() {
        val u = unit ?: return
        val t = track ?: return
        val pack = t.selectedPack(store.state.value.settings.subtitleId)
        val cid = playingCourseId.ifBlank { CourseHolder.course.id }
        val pkg = AppGraph.registry.get(cid) ?: return
        val request = timelineRequest?.takeIf {
            it.matches(pkg.id, u.id, t.variant, pack?.id.orEmpty())
        } ?: return
        val generation = ++timelineGeneration
        val key = lrcKey(t, pack)
        val pos = player?.currentPosition ?: 0L
        scope.launch {
            val url = pkg.absolute(pack?.file ?: t.lrc)
            val lrc = cache.localLrc(cid, u.id, key)
                ?: cache.ensureLrc(url, cid, u.id, key)
            if (!isCurrentTimeline(request, generation)) return@launch
            val dur = player?.duration?.takeIf { it > 0L } ?: 0L
            val parsed = LrcParser.parse(lrc.orEmpty(), dur)
            lastSegEndFallback = dur <= 0L && parsed.isNotEmpty()
            useTimeline(parsed, pos, pack?.segmentation)
            trace("lrcReloaded segs=${parsed.size} chapters=${chapters.size} pack=${pack?.id ?: "none"} pos=$pos")
        }
    }

    /**
     * 切换字幕包（同一音频可挂多个）：保持播放位置重读时间轴与分段，
     * 并把选择记到设置里，下一课优先用同一个包。
     */
    fun setSubtitlePack(id: String) {
        val u = unit ?: return
        val t = track ?: return
        val pack = t.pack(id) ?: return
        val cur = store.state.value.settings.subtitleId
        if (cur == pack.id && segments.isNotEmpty()) return
        store.setSettings(store.state.value.settings.copy(subtitleId = pack.id))
        val cid = playingCourseId.ifBlank { CourseHolder.course.id }
        val pkg = AppGraph.registry.get(cid) ?: CourseHolder.course
        val request = TimelineRequest(pkg.id, u.id, t.variant, pack.id)
        timelineRequest = request
        val generation = ++timelineGeneration
        val key = lrcKey(t, pack)
        val pos = player?.currentPosition ?: 0L
        scope.launch {
            val url = pkg.absolute(pack.file)
            val lrc = cache.ensureLrc(url, cid, u.id, key)
            if (unit?.id != u.id) return@launch
            val dur = player?.duration?.takeIf { it > 0L } ?: 0L
            val parsed = LrcParser.parse(lrc.orEmpty(), dur)
            lastSegEndFallback = dur <= 0L && parsed.isNotEmpty()
            useTimeline(parsed, pos, pack.segmentation)
            trace("subtitlePack id=${pack.id} segs=${parsed.size} chapters=${chapters.size}")
        }
    }

    /** 隐私设置变化后重刷元数据并强制刷新系统通知。 */
    @Suppress("DEPRECATION")
    fun refreshPrivacy() {
        publishMetadata()
        mediaSession?.let { onUpdateNotification(it) }
    }

    fun clearError() = PlaybackBus.patch { it.copy(error = null) }

    fun prefetch(unitId: String) {
        val pkg = CourseHolder.course
        val u = pkg.units.firstOrNull { it.id == unitId } ?: return
        val t = CourseHolder.trackOf(u, store.state.value.settings.variant)
        val cid = pkg.id
        scope.launch {
            cache.ensureLrc(pkg.absolute(t.lrc), cid, u.id, t.variant)
            cache.ensureAudio(pkg.absolute(t.url), cid, u.id, t.variant, t.extension())
        }
    }

    /** 整门课批量缓存（当前课程），后台跑，进度从 AppGraph.prefetch.job 读。 */
    fun prefetchCourse(courseId: String = CourseHolder.course.id) {
        AppGraph.prefetch.cacheInBackground(courseId)
    }

    fun clearCache() = cache.clearAll()

    // ---------- 系统媒体键 ----------

    private inner class SessionCallback : MediaSession.Callback {
        override fun onConnect(
            session: MediaSession,
            controller: MediaSession.ControllerInfo
        ): MediaSession.ConnectionResult {
            val commands = MediaSession.ConnectionResult.DEFAULT_PLAYER_COMMANDS.buildUpon()
                .add(Player.COMMAND_SEEK_TO_NEXT)
                .add(Player.COMMAND_SEEK_TO_PREVIOUS)
                .add(Player.COMMAND_SEEK_TO_NEXT_MEDIA_ITEM)
                .add(Player.COMMAND_SEEK_TO_PREVIOUS_MEDIA_ITEM)
                .build()
            return MediaSession.ConnectionResult.accept(
                MediaSession.ConnectionResult.DEFAULT_SESSION_COMMANDS,
                commands
            )
        }

    }

    /**
     * 用标准 ForwardingPlayer 接管「上一曲 / 下一曲」。
     * 锁屏、耳机、蓝牙、车机媒体键都由 MediaSession 转发到这里，
     * 再按 App 设置路由到「切课」或「切句」。
     */
    private class RoutingPlayer(
        delegate: Player,
        private val onNext: () -> Unit,
        private val onPrev: () -> Unit
    ) : ForwardingPlayer(delegate) {
        override fun seekToNext() = onNext()
        override fun seekToPrevious() = onPrev()
        override fun seekToNextMediaItem() = onNext()
        override fun seekToPreviousMediaItem() = onPrev()

        override fun isCommandAvailable(command: Int): Boolean = when (command) {
            Player.COMMAND_SEEK_TO_NEXT,
            Player.COMMAND_SEEK_TO_PREVIOUS,
            Player.COMMAND_SEEK_TO_NEXT_MEDIA_ITEM,
            Player.COMMAND_SEEK_TO_PREVIOUS_MEDIA_ITEM -> true
            else -> super.isCommandAvailable(command)
        }

        override fun getAvailableCommands(): Player.Commands =
            super.getAvailableCommands().buildUpon()
                .add(Player.COMMAND_SEEK_TO_NEXT)
                .add(Player.COMMAND_SEEK_TO_PREVIOUS)
                .add(Player.COMMAND_SEEK_TO_NEXT_MEDIA_ITEM)
                .add(Player.COMMAND_SEEK_TO_PREVIOUS_MEDIA_ITEM)
                .build()
    }

    /** 媒体键语义由 App 设置决定：切句或切课。锁屏 / 耳机 / 蓝牙 / 车机统一走这里。 */
    private fun skipByMediaKey(next: Boolean) {
        if (next) skipNext() else skipPrev()
    }

    // ---------- 完全隐身：标准通知接口 + 锁屏可见性 ----------

    /**
     * 包装系统默认的 MediaNotification.Provider：界面仍由 SystemUI 渲染、不自绘，
     * 只在隐身模式下把通知设为 VISIBILITY_SECRET，锁屏上连媒体通知都不出现。
     */
    private fun installNotificationPrivacy() {
        val delegate = DefaultMediaNotificationProvider(this)
        setMediaNotificationProvider(object : MediaNotification.Provider {
            override fun createNotification(
                session: MediaSession,
                customLayout: ImmutableList<CommandButton>,
                actionFactory: MediaNotification.ActionFactory,
                callback: MediaNotification.Provider.Callback
            ): MediaNotification {
                val base = delegate.createNotification(session, customLayout, actionFactory, callback)
                val hidden = store.state.value.settings.displayMode == "hidden"
                base.notification.visibility = if (hidden) {
                    Notification.VISIBILITY_SECRET
                } else {
                    Notification.VISIBILITY_PUBLIC
                }
                return base
            }

            override fun handleCustomCommand(
                session: MediaSession,
                action: String,
                extras: Bundle
            ): Boolean = delegate.handleCustomCommand(session, action, extras)
        })
    }

    // ---------- 蓝牙断开暂停（A2DP sink 断开会发 AUDIO_BECOMING_NOISY） ----------

    private fun registerNoisyReceiver() {
        val r = object : BroadcastReceiver() {
            override fun onReceive(context: Context?, intent: Intent?) {
                if (intent?.action == AudioManager.ACTION_AUDIO_BECOMING_NOISY &&
                    store.state.value.settings.btPause
                ) {
                    player?.pause()
                    PlaybackBus.patch { it.copy(isPlaying = false) }
                }
            }
        }
        noisyReceiver = r
        ContextCompat.registerReceiver(
            this,
            r,
            IntentFilter(AudioManager.ACTION_AUDIO_BECOMING_NOISY),
            ContextCompat.RECEIVER_NOT_EXPORTED
        )
    }

    // ---------- 元数据（锁屏显示内容可隐藏） ----------

    private fun buildMetadata(): MediaMetadata {
        val s = store.state.value.settings
        val u = unit
        val lesson = "Lesson ${u?.index ?: 0}"
        val song = u?.title ?: "Lingua"
        val seg = segments.getOrNull(currentSeg)
        val lyric = seg?.en?.trim().orEmpty()
        return when (s.displayMode) {
            // 完全隐身：不写任何可推断「在学习」或课程内容的文字
            "hidden" -> MediaMetadata.Builder()
                .setTitle(" ")
                .setArtist(" ")
                .setDisplayTitle(" ")
                .setSubtitle(" ")
                .build()
            "title" -> MediaMetadata.Builder()
                .setTitle(song)
                .setArtist(lesson)
                .setDisplayTitle(song)
                .setSubtitle(lesson)
                .build()
            else -> {
                // 部分车机把 Artist 行显示在 Title 上方。蓝牙 A2DP 下按设置交换
                // Title/Artist；DisplayTitle/Subtitle 始终保留“歌名 / 歌词”的语义，
                // 这样 Android Auto、通知栏和车机不会各显示一套相反的文本。
                val swap = s.btSwap && lyric.isNotBlank() && onBluetoothA2dp()
                val primary = if (swap) lyric else song
                val secondary = if (swap) song else lyric.ifBlank { lesson }
                MediaMetadata.Builder()
                    .setTitle(primary)
                    .setArtist(secondary)
                    .setDisplayTitle(song)
                    .setSubtitle(lyric.ifBlank { lesson })
                    .setAlbumTitle("${CourseHolder.course.title} · $lesson")
                    .build()
            }
        }
    }

    private fun onBluetoothA2dp(): Boolean {
        val am = getSystemService(AudioManager::class.java) ?: return false
        return am.getDevices(AudioManager.GET_DEVICES_OUTPUTS)
            .any { it.type == AudioDeviceInfo.TYPE_BLUETOOTH_A2DP }
    }

    /** 当前出声通道，诊断「上一句尾巴」时用来判断是否受蓝牙/耳机输出延迟影响。 */
    private fun audioRoute(): String {
        val am = getSystemService(AudioManager::class.java) ?: return "unknown"
        val devices = am.getDevices(AudioManager.GET_DEVICES_OUTPUTS)
        return when {
            devices.any {
                it.type == AudioDeviceInfo.TYPE_BLUETOOTH_A2DP ||
                    it.type == AudioDeviceInfo.TYPE_BLUETOOTH_SCO ||
                    it.type == AudioDeviceInfo.TYPE_BLE_HEADSET
            } -> "bt"
            devices.any {
                it.type == AudioDeviceInfo.TYPE_WIRED_HEADPHONES ||
                    it.type == AudioDeviceInfo.TYPE_WIRED_HEADSET ||
                    it.type == AudioDeviceInfo.TYPE_USB_HEADSET ||
                    it.type == AudioDeviceInfo.TYPE_USB_DEVICE
            } -> "wired"
            else -> "speaker"
        }
    }

    /**
     * 逐句刷新 MediaMetadata，SystemUI 据此更新通知栏 / 锁屏。
     * [force] 供明确安排在 seek 之前的刷新使用；其余情况在 seek 未落位时直接跳过，
     * 避免 replaceMediaItem 的位置补偿覆盖刚发出的目标位置。
     */
    private fun publishMetadata(force: Boolean = false) {
        val p = player ?: return
        if (!force && seekTargetMs >= 0L) return
        val idx = p.currentMediaItemIndex
        val item = p.currentMediaItem ?: return
        if (idx < 0) return
        val before = p.currentPosition
        p.replaceMediaItem(idx, item.buildUpon().setMediaMetadata(buildMetadata()).build())
        if (seekTargetMs < 0L && kotlin.math.abs(p.currentPosition - before) > 500L) seekSafe(before)
    }

    // ---------- 逐句推进 / 学习时长 ----------

    /**
     * 「听完一课」统一入口：音频自然播完、逐句暂停停在末句、单句/章节循环读完末句，
     * 都算听完。后者音频根本不会走到 STATE_ENDED，所以 ticker 的末句判定也要调这里。
     * 幂等：同一课只写一次 store（mutate 会落盘）。
     */
    private fun markLessonFinished() {
        if (lessonFinished) return
        val unitId = unit?.id ?: return
        lessonFinished = true
        val cid = playingCourseId.ifBlank { CourseHolder.course.id }
        store.markCompleted(cid, unitId)
        // 播完后把续播锚点归零：否则同一课的下一轮（复习任务 / 重播）会从末句开始，
        // 表现为播完又从最后一句反复播放。毫秒位置显式报 0，让另一端的秒级续播也归零。
        writeProgress(unitId, 0, cid, posMs = 0L)
        // 计划任务播完整课即记为一次复习
        val item = queue.getOrNull(queuePos) ?: return
        val stage = item.planStage ?: return
        store.completePlanTask(item.ref.courseId.ifBlank { cid }, item.ref.unitId, stage)
    }

    private val playerListener = object : Player.Listener {
        override fun onIsPlayingChanged(isPlaying: Boolean) {
            val p = player
            verboseTrace {
                "isPlaying=$isPlaying pos=${p?.currentPosition ?: -1L} " +
                    "playWhenReady=${p?.playWhenReady} route=${audioRoute()}"
            }
        }

        override fun onPlaybackStateChanged(state: Int) {
            if (state == Player.STATE_ENDED) {
                // 先把实际听到的位置落盘，再由 markLessonFinished 把锚点归零，
                // 顺序不能反：否则归零会被随后 flush 的末句位置覆盖。
                flushPending()
                markLessonFinished()
                // 定时关闭选了「本课播完就停」：不进入下一课 / 队列
                if (sleepStopAtUnitEnd) {
                    sleepStopAtUnitEnd = false
                    player?.pause()
                    PlaybackBus.patch { it.copy(isPlaying = false, sleepAtUnitEnd = false) }
                    trace("sleep stop at lesson end")
                    return
                }
                val loop = store.state.value.settings.loopMode
                val sentenceMode = store.state.value.settings.sentenceMode
                val hasQueue = queue.isNotEmpty()
                val hasNextInQueue = hasQueue && queuePos + 1 < queue.size
                // 不能在播放器 listener 回调里重入地 setMediaItem / prepare / play：
                // 交给主线程下一拍处理，否则可能停在 ENDED 但 playWhenReady 仍为 true，
                // 表现为末句反复 seek、卡住循环。
                handler.post {
                    // 清掉挂起的 seek，避免落位回调再把旧位置拉起来。
                    resetSeekPending()
                    when (endOfLessonAction(
                        loop, hasQueue, hasNextInQueue, sentenceMode, segments.isNotEmpty()
                    )) {
                        // 单句循环碰到底：末句正好在音频结尾，交给 ticker 的句尾判定
                        // 决定「再重复一遍」还是「整课结束」，这里不能把状态改成暂停。
                        EndOfLessonAction.NONE -> Unit
                        EndOfLessonAction.RESTART_LESSON -> {
                            currentSeg = 0
                            segRepeat = 0
                            publishMetadata()
                            seekSafe(0L, playAfterSeek = true)
                        }
                        // 有下一条先顺序推进；列表循环只在播到队列末尾时回绕到第一条。
                        EndOfLessonAction.NEXT_QUEUE_ITEM -> playQueueAt(queuePos + 1)
                        EndOfLessonAction.LOOP_QUEUE -> playQueueAt(0)
                        // 队列播完到边界：停掉播放器并给动作，不静默停住也不回绕。
                        EndOfLessonAction.BOUNDARY -> {
                            player?.pause()
                            PlaybackBus.patch {
                                it.copy(
                                    isPlaying = false,
                                    error = "已经是队列最后一个",
                                    boundary = "last"
                                )
                            }
                        }
                        // 无显式队列：列表循环按教材顺序推进并回绕，顺序播放只进下一课。
                        EndOfLessonAction.NEXT_LESSON ->
                            playNextLessonOnEnd(wrapToFirst = loop == "queue")
                        EndOfLessonAction.PAUSE -> {
                            player?.pause()
                            PlaybackBus.patch { it.copy(isPlaying = false) }
                        }
                    }
                }
            }
        }

        /**
         * Media3 事件驱动的落位确认：seek 真正生效后位置会落在目标附近，
         * 这时才清 pending 并执行调用方挂起的 play。轮询只负责超时兜底。
         */
        override fun onPositionDiscontinuity(
            oldPosition: Player.PositionInfo,
            newPosition: Player.PositionInfo,
            reason: Int
        ) {
            if (reason != Player.DISCONTINUITY_REASON_SEEK) return
            if (seekTargetMs < 0L) return
            if (kotlin.math.abs(newPosition.positionMs - seekTargetMs) <= SEEK_SETTLED_TOLERANCE_MS) {
                settleSeek()
            }
        }

        override fun onPlayerError(error: PlaybackException) {
            RemoteLog.log("Player", "error ${error.errorCodeName}: ${error.message}")
            val u = unit
            val t = track
            if (!fallbackUsed && u != null && t != null) {
                val alt = u.audio.firstOrNull { it.variant != t.variant && it.url.isNotBlank() }
                if (alt != null) {
                    fallbackUsed = true
                    startPlayback(u, alt, currentSeg, true, false)
                    return
                }
            }
            handleLoadFailure("播放失败：${error.message ?: "音频外链暂时不可用"}，可稍后重试或先缓存该课")
        }
    }

    private val ticker = object : Runnable {
        override fun run() {
            val p = player
            if (p != null) {
                val pos = p.currentPosition.coerceAtLeast(0L)
                val dur = p.duration.takeIf { it > 0 } ?: 0L
                // 时长就绪后回填末句 endMs：LRC 解析时用的是「起始 + 4s」兜底，
                // 不修正的话末句会在音频真正结束前就触发句尾判定。
                if (dur > 0L && lastSegEndFallback && baseSegments.isNotEmpty()) {
                    // 修正在原始时间轴上，偏移统一由 shift 施加；
                    // 直接改 segments 会让下一次调节偏移把这次修正再平移一遍。
                    baseSegments = LrcParser.fitMediaDuration(baseSegments, dur)
                    segments = LrcParser.shift(baseSegments, subtitleOffsetMs())
                    val pack = track?.selectedPack(store.state.value.settings.subtitleId)
                    chapters = Chaptering.build(baseSegments, pack?.segmentation)
                    PlaybackBus.patch {
                        it.copy(segments = segments, chapters = chapters)
                    }
                    trace("segEndFixed last=${baseSegments.last().startMs}-$dur offset=${subtitleOffsetMs()}")
                    lastSegEndFallback = false
                }
                val nowMs = SystemClock.elapsedRealtime()
                // 起播超时判定放在 ticker（200ms 一拍），这里不做重活。
                if (p.playbackState == Player.STATE_BUFFERING &&
                    loadStartedAtMs > 0L &&
                    nowMs - loadStartedAtMs > LOAD_TIMEOUT_MS
                ) {
                    handleLoadFailure("10 秒还没加载出来，先跳到下一条")
                    handler.postDelayed(this, 200)
                    return
                }
                // 任何一条真正起播：清零连续失败计数并摘掉「稍后重试」标记。
                if (p.isPlaying && loadStartedAtMs > 0L) {
                    stallCount = 0
                    loadStartedAtMs = 0L
                    if (queuePos in queue.indices && retryItems.remove(queuePos)) publishQueue()
                }
                var settling = seekTargetMs >= 0L
                if (settling) {
                    // 事件确认优先；这里只做容差复核与超时兜底，pending 的 play 一并执行
                    if (kotlin.math.abs(pos - seekTargetMs) <= SEEK_SETTLED_TOLERANCE_MS ||
                        nowMs > seekGuardUntil
                    ) {
                        settleSeek()
                        settling = false
                    }
                }
                // 定时关闭：到点直接暂停，后面的句尾判定不再执行（下一拍 isPlaying=false 自然跳过）
                if (sleepAtMs > 0L && nowMs >= sleepAtMs) {
                    sleepAtMs = 0L
                    p.pause()
                    PlaybackBus.patch { it.copy(isPlaying = false, sleepRemainMs = 0L) }
                    trace("sleep reached")
                }
                // A-B 复读：到 B 点回到 A 点。优先于句尾判定，否则会被单句循环抢走
                val abA = abStartMs
                val abB = abEndMs
                if (abA >= 0L && abB > abA && !settling && p.isPlaying && pos >= abB - 40L) {
                    currentSeg = LrcParser.segmentAt(segments, abA)
                    segRepeat = 0
                    seekSafe(abA)
                    PlaybackBus.patch { it.copy(positionMs = abA, currentSeg = currentSeg) }
                    handler.postDelayed(this, 200)
                    return
                }
                val idx = LrcParser.segmentAt(segments, pos)
                // 判定必须用 currentSeg（而不是 idx），且必须排在「自然推进」之前：
                // tick 是 200ms 一次，pos 跨过 endMs 时 idx 已经指向下一句，
                // 若先推进 currentSeg，这一句的句尾就永远等不到，表现为「从不重复」。
                val cur = segments.getOrNull(currentSeg)
                val prefs = store.state.value.settings
                if (nowMs - lastTraceMs >= 1_000L) {
                    lastTraceMs = nowMs
                    verboseTrace {
                        "tick pos=$pos idx=$idx seg=$currentSeg " +
                            "cur=${cur?.startMs}-${cur?.endMs} settling=$settling " +
                            "repeat=$segRepeat loop=${prefs.loopMode} sent=${prefs.sentenceMode} " +
                            "chapter=${chapterAt(currentSeg)?.let { "${it.startSeg}-${it.endSeg}" } ?: "-"} " +
                            "playing=${p.isPlaying} segs=${segments.size}"
                    }
                }
                // 只有明确开了循环/逐句暂停，才允许用 ENDED 状态兜末句判定。
                // 顺序播放播完已经被 listener 推进或停住，这里不能再按“还在播”反复 seek。
                val looping = prefs.loopMode == "sentence" ||
                    prefs.loopMode == "chapter" || prefs.sentenceMode
                val endedAtTail = shouldUseEndedTail(
                    looping, p.playbackState, p.playWhenReady
                )
                // 正偏移时末句 endMs 会落音频总时长之后，音频自然结束后永远等不到
                // 「pos 越过 endMs」；末句且已 ENDED 时兜一次，保住单句循环/逐句暂停。
                val atSegEnd = !settling && cur != null &&
                    (p.isPlaying || endedAtTail) &&
                    (pos >= cur.endMs - 40L || (endedAtTail && currentSeg == segments.lastIndex))
                if (atSegEnd && looping) {
                    // 末句结尾即整课听完：逐句暂停/循环模式下音频走不到 STATE_ENDED，
                    // 完成状态和计划任务都在这里补记（markLessonFinished 幂等）。
                    if (currentSeg == segments.lastIndex) markLessonFinished()
                    verboseTrace {
                        "segEnd pos=$pos cur=${cur!!.startMs}-${cur.endMs} idx=$currentSeg " +
                            "loop=${prefs.loopMode} sentence=${prefs.sentenceMode} " +
                            "chapter=${chapterAt(currentSeg)?.let { "${it.startSeg}-${it.endSeg}" } ?: "-"} " +
                            "repeat=$segRepeat/${prefs.sentenceRepeat}"
                    }
                    when {
                        prefs.loopMode == "sentence" -> {
                            val target = prefs.sentenceRepeat
                            when {
                                // 0 = 不限次数，保持原来的单句死循环
                                target <= 0 -> seekSafe(cur.startMs)
                                segRepeat + 1 < target -> {
                                    segRepeat++
                                    seekSafe(cur.startMs)
                                }
                                else -> {
                                    // 这句读够 n 遍，顺序进入下一句
                                    segRepeat = 0
                                    val next = currentSeg + 1
                                    if (next < segments.size) {
                                        currentSeg = next
                                        publishMetadata(force = true)
                                        seekSafe(segments[next].startMs)
                                    } else {
                                        // 单篇循环：末句读够 n 遍后回到文章开头继续
                                        currentSeg = 0
                                        publishMetadata(force = true)
                                        seekSafe(0L, playAfterSeek = true)
                                    }
                                }
                            }
                        }
                        prefs.loopMode == "chapter" -> {
                            val chapter = chapterAt(currentSeg)
                            val chapterStart = chapter?.startSeg ?: currentSeg
                            if (chapter != null && currentSeg < chapter.endSeg) {
                                // 章内只推进句子指针，让音频自然连播。逐句 seek 会让每一句
                                // 都断流，而且句尾判定比下一句起点早 60ms、轮询又是 200ms 一次，
                                // seek 回句首会倒播已经播过的一小段。
                                segRepeat = 0
                                currentSeg += 1
                                publishMetadata()
                            } else {
                                val startMs = segments.getOrNull(chapterStart)?.startMs ?: cur.startMs
                                val target = prefs.sentenceRepeat
                                when {
                                    target <= 0 -> loopChapterBack(chapterStart, startMs)
                                    segRepeat + 1 < target -> {
                                        segRepeat++
                                        loopChapterBack(chapterStart, startMs)
                                    }
                                    else -> {
                                        // 本章读够 n 遍，进入下一章；末章回到第一章
                                        segRepeat = 0
                                        val next = (chapter?.endSeg ?: currentSeg) + 1
                                        if (next < segments.size) {
                                            currentSeg = next
                                            publishMetadata(force = true)
                                            seekSafe(segments[next].startMs)
                                        } else {
                                            val first = chapters.firstOrNull()?.startSeg ?: 0
                                            currentSeg = first
                                            publishMetadata(force = true)
                                            seekSafe(segments.getOrNull(first)?.startMs ?: 0L,
                                                playAfterSeek = true)
                                        }
                                    }
                                }
                            }
                        }
                        prefs.sentenceMode -> {
                            p.pause()
                            seekSafe(cur.startMs)
                        }
                    }
                } else {
                    // 只有「自然播进下一句」才推进计数。seek 回句首时 pos 可能
                    // 还落在上一句末尾，跟着回退会把 segRepeat 清零。
                    // 反过来，整课循环回到开头时要允许句子指针往回走，否则字幕卡在末句。
                    if (!settling && segments.isNotEmpty() && idx != currentSeg) {
                        val rewound = cur != null && pos < cur.startMs
                        if (idx > currentSeg || rewound) {
                            currentSeg = idx
                            segRepeat = 0
                            publishMetadata()
                        }
                    }
                }
                if (p.isPlaying) {
                    val now = SystemClock.elapsedRealtime()
                    if (lastTickMs == 0L) lastTickMs = now
                    val dt = now - lastTickMs
                    if (dt in 100..800) pendingMs += dt
                    lastTickMs = now
                    if (pendingMs >= 10_000L) flushPending()
                } else {
                    flushPending()
                    lastTickMs = 0L
                }
                // 「本课播完就停」：逐句暂停/循环模式下音频到不了 STATE_ENDED，只能在这里收尾
                if (sleepStopAtUnitEnd && lessonFinished && p.isPlaying) {
                    sleepStopAtUnitEnd = false
                    p.pause()
                    trace("sleep stop at unit end")
                }
                PlaybackBus.patch {
                    it.copy(
                        positionMs = pos,
                        durationMs = dur,
                        currentSeg = currentSeg,
                        isPlaying = p.isPlaying,
                        buffering = p.playbackState == Player.STATE_BUFFERING,
                        sleepRemainMs = if (sleepAtMs > 0L) {
                            (sleepAtMs - nowMs).coerceAtLeast(0L)
                        } else {
                            0L
                        },
                        sleepAtUnitEnd = sleepStopAtUnitEnd && !lessonFinished
                    )
                }
            }
            handler.postDelayed(this, 200)
        }
    }
}
