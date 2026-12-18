package com.lingua.app.player

import com.lingua.app.data.course.Chapter
import com.lingua.app.data.course.Segment
import com.lingua.app.data.store.Ref
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow

/** 队列条目：普通播单条目 planStage 为空；来自学习计划的条目会在播完后自动记一次复习。 */
data class QueueItem(val ref: Ref, val planStage: Int? = null)

data class PlayState(
    val unitId: String = "",
    val courseId: String = "",
    val unitIndex: Int = 0,
    val unitTitle: String = "",
    val trackLabel: String = "",
    val segments: List<Segment> = emptyList(),
    val chapters: List<Chapter> = emptyList(),
    val currentSeg: Int = 0,
    val positionMs: Long = 0L,
    val durationMs: Long = 0L,
    val isPlaying: Boolean = false,
    val buffering: Boolean = false,
    val cached: Boolean = false,
    /** 字幕轨状态：null=加载中/未知，false=课程包未提供时间轴，true=已解析出逐句字幕。 */
    val subtitles: Boolean? = null,
    val error: String? = null,
    /** A-B 复读区间（毫秒）；abStartMs < 0 表示未启用。 */
    val abStartMs: Long = -1L,
    val abEndMs: Long = -1L,
    /** 定时关闭剩余毫秒；0 表示没有时间档，具体看 [sleepAtUnitEnd]。 */
    val sleepRemainMs: Long = 0L,
    /** 定时关闭选了「本课播完就停」。 */
    val sleepAtUnitEnd: Boolean = false,
    /** 进度归属：learn（今日学习）| pl:<播单id>。播单播放不回写 learn。 */
    val playScope: String = "learn",
    /** 给 UI 显示的进度来源，例如「播单「新概念英语 第一册」」。 */
    val playScopeLabel: String = "",
    /** 队列边界：null | "first" | "last"；列表循环档不显示。 */
    val boundary: String? = null
) {
    /**
     * 不同教材可能存在相同的 unitId（如都叫 u01），
     * 判断「是不是这一课」必须课程 + 单元一起比，只看 unitId 会误判播放状态。
     */
    fun isUnit(courseId: String, unitId: String): Boolean =
        this.courseId == courseId && this.unitId == unitId
}

/**
 * 当前播放队列（给播放页的「播放列表」用）。
 * refs 为空表示没有显式队列，此时列表按当前课程的全部单元兜底。
 */
data class QueueState(
    val refs: List<Ref> = emptyList(),
    val position: Int = -1,
    val label: String = "",
    /** 与 refs 一一对应的计划阶段；-1 表示普通播单条目（没有「今天学过」的概念）。 */
    val stages: List<Int> = emptyList(),
    /** 下标 -> 失效原因：课程已移除 / 课程包里没有这一课 / 没有可用音频。 */
    val invalid: Map<Int, String> = emptyMap(),
    /** 加载超时被跳过的下标，UI 标「稍后重试」。 */
    val retry: Set<Int> = emptySet()
)

/** 同一进程内 UI 与播放服务共享的状态通道（不放教材内容，只放当前播放态）。 */
object PlaybackBus {
    private val _state = MutableStateFlow(PlayState())
    val state: StateFlow<PlayState> = _state

    private val _queue = MutableStateFlow(QueueState())
    val queue: StateFlow<QueueState> = _queue

    fun emit(s: PlayState) {
        _state.value = s
    }

    fun patch(fn: (PlayState) -> PlayState) {
        _state.value = fn(_state.value)
    }

    fun emitQueue(s: QueueState) {
        _queue.value = s
    }
}

/** UI 直连服务；服务尚未创建时先排队，attach 后补发，避免首个播放命令丢失。 */
object PlayerApi {
    @Volatile
    private var service: PlaybackService? = null
    private val pending = mutableListOf<(PlaybackService) -> Unit>()

    fun attach(s: PlaybackService) {
        val list = synchronized(this) {
            service = s
            val copy = pending.toList()
            pending.clear()
            copy
        }
        list.forEach { it.invoke(s) }
    }

    fun detach(s: PlaybackService) {
        synchronized(this) { if (service === s) service = null }
    }

    fun act(block: (PlaybackService) -> Unit) {
        val s = service
        if (s != null) {
            block(s)
        } else {
            synchronized(this) {
                val s2 = service
                if (s2 != null) block(s2) else pending.add(block)
            }
        }
    }
}
