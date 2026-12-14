package com.lingua.app.ui.screens

import android.content.ClipData
import android.content.ClipboardManager
import android.content.Context
import android.net.Uri
import androidx.compose.animation.animateColorAsState
import androidx.compose.animation.core.tween
import androidx.compose.foundation.ExperimentalFoundationApi
import androidx.compose.foundation.background
import androidx.compose.foundation.interaction.DragInteraction
import androidx.compose.foundation.clickable
import androidx.compose.foundation.combinedClickable
import androidx.compose.foundation.gestures.detectHorizontalDragGestures
import androidx.compose.foundation.gestures.detectVerticalDragGestures
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.BoxWithConstraints
import androidx.compose.foundation.layout.offset
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.ColumnScope
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxHeight
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.itemsIndexed
import androidx.compose.foundation.lazy.rememberLazyListState
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.automirrored.filled.ArrowBack
import androidx.compose.material.icons.automirrored.filled.List
import androidx.compose.material.icons.automirrored.filled.PlaylistPlay
import androidx.compose.material.icons.filled.Check
import androidx.compose.material.icons.filled.Favorite
import androidx.compose.material.icons.filled.KeyboardArrowDown
import androidx.compose.material.icons.filled.FavoriteBorder
import androidx.compose.material.icons.filled.MoreVert
import androidx.compose.material.icons.filled.Pause
import androidx.compose.material.icons.filled.PlayArrow
import androidx.compose.material.icons.filled.PlayCircleOutline
import androidx.compose.material.icons.filled.Repeat
import androidx.compose.material.icons.filled.Replay
import androidx.compose.material.icons.filled.SkipNext
import androidx.compose.material.icons.filled.SkipPrevious
import androidx.compose.material.icons.filled.Speed
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.DropdownMenu
import androidx.compose.material3.DropdownMenuItem
import androidx.compose.material3.HorizontalDivider
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.RangeSlider
import androidx.compose.material3.Slider
import androidx.compose.material3.SliderDefaults
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.collectAsState
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableFloatStateOf
import androidx.compose.runtime.mutableIntStateOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.Brush
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.graphicsLayer
import androidx.compose.ui.input.pointer.pointerInput
import androidx.compose.ui.hapticfeedback.HapticFeedbackType
import androidx.compose.ui.input.pointer.util.VelocityTracker
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.platform.LocalHapticFeedback
import androidx.compose.ui.platform.LocalDensity
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextAlign
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import androidx.compose.ui.window.Dialog
import androidx.compose.ui.window.DialogProperties
import com.lingua.app.data.course.CourseHolder
import com.lingua.app.data.store.AppGraph
import com.lingua.app.data.store.Plan
import com.lingua.app.data.store.Ref
import com.lingua.app.data.store.StoreState
import com.lingua.app.data.store.SubtitleOffset
import com.lingua.app.player.PlayState
import com.lingua.app.player.PlaybackBus
import com.lingua.app.player.PlayerApi
import com.lingua.app.ui.NavState
import com.lingua.app.ui.PlayerSheet
import com.lingua.app.ui.Screen
import com.lingua.app.ui.UiToast
import com.lingua.app.ui.openExternalVideo
import com.lingua.app.ui.pullDownToCollapse
import com.lingua.app.ui.components.VideoDialog
import com.lingua.app.ui.components.HoldDragPicker
import com.lingua.app.ui.components.SKIP_OPTIONS
import com.lingua.app.ui.components.fmtSpeed
import com.lingua.app.ui.theme.DarkPlayerColors
import com.lingua.app.ui.theme.PlayerBg
import com.lingua.app.ui.theme.PlayerCard
import com.lingua.app.ui.theme.PlayerInk
import com.lingua.app.ui.theme.PlayerMuted
import kotlin.math.abs

@OptIn(ExperimentalFoundationApi::class)
@Composable
fun PlayerScreen(nav: NavState, store: StoreState, play: PlayState, sheet: PlayerSheet) {
    MaterialTheme(colorScheme = DarkPlayerColors) {
        val segments = play.segments
        val current = segments.getOrNull(play.currentSeg)
        val granularity = store.settings.subGranularity
        val transcript = remember(segments.size, play.chapters, granularity) {
            transcriptRows(segments.size, play.chapters, granularity)
        }
        val listState = rememberLazyListState()
        fun setGranularity(value: String) {
            AppGraph.store.setSettings(store.settings.copy(subGranularity = value))
        }
        // 「切什么」单独控制按钮语义；听法面板只管循环 / 暂停 / AB。
        fun setSkipMode(value: String) {
            AppGraph.store.setSettings(store.settings.copy(skipMode = value))
        }
        var showSpeed by remember { mutableStateOf(false) }
        var showListen by remember { mutableStateOf(false) }
        var showChapters by remember { mutableStateOf(false) }
        var showQueue by remember { mutableStateOf(false) }
        var showMore by remember { mutableStateOf(false) }
        var showSubtitleOffset by remember { mutableStateOf(false) }
        var showVideo by remember { mutableStateOf(false) }
        var resumeAfterVideo by remember { mutableStateOf(false) }
        var dragging by remember { mutableStateOf(false) }
        var dragValue by remember { mutableFloatStateOf(0f) }
        var followCurrent by remember { mutableStateOf(true) }

        var menuSeg by remember { mutableIntStateOf(-1) }
        var abMode by remember { mutableStateOf(false) }
        var abDraft by remember { mutableStateOf(0f..1f) }
        var showSleep by remember { mutableStateOf(false) }

        // 播放列表：有显式队列（播单/今日计划）就用它，否则用当前课程的全部单元兜底
        val queueState by PlaybackBus.queue.collectAsState()
        val playingPkg = remember(play.courseId) {
            if (play.courseId.isBlank()) CourseHolder.course
            else AppGraph.registry.get(play.courseId) ?: CourseHolder.course
        }
        val queueRefs = remember(queueState.refs, playingPkg) {
            if (queueState.refs.isNotEmpty()) queueState.refs
            else playingPkg.units.map { Ref(it.id, -1, playingPkg.id) }
        }
        val queuePos = if (queueState.refs.isNotEmpty()) queueState.position
        else queueRefs.indexOfFirst { it.unitId == play.unitId }

        // 当前课的可选音轨（新版 / 1985 这类），供「更多」菜单切换
        val currentUnit = remember(play.unitId, playingPkg) {
            playingPkg.units.firstOrNull { it.id == play.unitId }
        }
        val swipeHasPrev = if (queueState.refs.isNotEmpty()) {
            queuePos > 0
        } else {
            currentUnit?.index?.let { index -> playingPkg.units.any { it.index < index } } == true
        }
        val swipeHasNext = if (queueState.refs.isNotEmpty()) {
            queuePos >= 0 && queuePos < queueRefs.lastIndex
        } else {
            currentUnit?.index?.let { index -> playingPkg.units.any { it.index > index } } == true
        }
        val audioTracks = currentUnit?.audio.orEmpty()
        val videoTrack = remember(audioTracks) { audioTracks.firstOrNull { it.isVideo() } }
        val externalVideo = currentUnit?.video
        val externalVideoUrl = remember(externalVideo) {
            listOfNotNull(
                externalVideo?.watch?.takeIf { it.isNotBlank() },
                externalVideo?.url?.takeIf { it.isNotBlank() },
                externalVideo?.embed?.takeIf { it.isNotBlank() },
                externalVideo?.bvid?.takeIf { it.isNotBlank() }?.let {
                    "https://www.bilibili.com/video/$it"
                }
            ).firstOrNull().orEmpty()
        }
        val hasVideo = (videoTrack?.url?.isNotBlank() == true) || externalVideoUrl.isNotBlank()
        val localVideo = remember(videoTrack, play.courseId, play.unitId) {
            videoTrack?.let {
                AppGraph.cache.cachedAudio(
                    play.courseId.ifBlank { playingPkg.id },
                    play.unitId,
                    it.variant,
                    it.extension()
                )
            }
        }
        val videoUri = localVideo?.let { Uri.fromFile(it).toString() }
            ?: videoTrack?.let { playingPkg.absolute(it.url) }.orEmpty()
        val ctx = LocalContext.current
        val haptics = LocalHapticFeedback.current
        // 同一音频可挂多个字幕包（不同语言 / 分段方案）
        val subtitlePacks = remember(play.unitId, playingPkg, store.settings.variant) {
            val t = audioTracks.firstOrNull { it.variant == store.settings.variant }
                ?: audioTracks.firstOrNull()
            t?.packs().orEmpty()
        }
        val selectedPackId = subtitlePacks.firstOrNull { it.id == store.settings.subtitleId }?.id
            ?: subtitlePacks.firstOrNull()?.id.orEmpty()

        val swipeThreshold = with(LocalDensity.current) { 64.dp.toPx() }
        var dragX by remember(play.unitId) { mutableFloatStateOf(0f) }
        var swiping by remember { mutableStateOf(false) }

        LaunchedEffect(play.unitId) {
            followCurrent = true
            menuSeg = -1
            abMode = false
            dragging = false
            dragX = 0f
        }
        LaunchedEffect(listState) {
            listState.interactionSource.interactions.collect { interaction ->
                if (interaction is DragInteraction.Start) followCurrent = false
            }
        }
        LaunchedEffect(play.currentSeg, play.unitId, segments.size, transcript, followCurrent, dragging) {
            if (!followCurrent || dragging || segments.isEmpty()) return@LaunchedEffect
            val listIndex = transcript.indexOfFirst { it.sentenceIndex == play.currentSeg } + 1
            if (listIndex <= 0) return@LaunchedEffect
            val info = listState.layoutInfo
            val viewportCenter = (info.viewportStartOffset + info.viewportEndOffset) / 2
            val itemCenter = info.visibleItemsInfo
                .firstOrNull { it.index == listIndex }
                ?.let { it.offset + it.size / 2 }
            if (itemCenter != null && abs(itemCenter - viewportCenter) < 24) return@LaunchedEffect
            val centerOffset = (info.viewportStartOffset - info.viewportEndOffset) / 3
            listState.animateScrollToItem(listIndex, centerOffset)
        }

        Column(
            Modifier
                .fillMaxSize()
                .background(Brush.verticalGradient(listOf(Color(0xFF151B29), PlayerBg)))
                .padding(horizontal = 22.dp)
        ) {
            // 顶部
            Row(
                Modifier
                    .fillMaxWidth()
                    .pullDownToCollapse(sheet) { sheet.settle(false) { nav.back() } }
                    .padding(top = 14.dp, bottom = 8.dp),
                verticalAlignment = Alignment.CenterVertically
            ) {
                IconButton(onClick = { sheet.settle(false) { nav.back() } }) {
                    Icon(Icons.AutoMirrored.Filled.ArrowBack, "返回", tint = PlayerInk)
                }
                Column(
                    Modifier
                        .weight(1f)
                        .clip(RoundedCornerShape(10.dp))
                        .clickable { goToCourse(nav, play) }
                ) {
                    Text(
                        play.unitTitle.ifBlank { "准备播放" },
                        fontSize = 16.sp,
                        fontWeight = FontWeight.SemiBold,
                        color = PlayerInk,
                        maxLines = 1
                    )
                    Text(
                        (if (play.courseId.isNotBlank()) AppGraph.registry.titleOf(play.courseId) + " · " else "") +
                            "Lesson ${play.unitIndex} · ${play.trackLabel}" +
                            if (play.cached) " · 离线" else "",
                        fontSize = 11.sp,
                        color = PlayerMuted,
                        maxLines = 1
                    )
                    if (play.chapters.isNotEmpty()) {
                        val chapterIndex = play.chapters.indexOfFirst { it.contains(play.currentSeg) }
                        Row(
                            Modifier
                                .clip(RoundedCornerShape(6.dp))
                                .clickable { showChapters = true }
                                .padding(vertical = 2.dp),
                            verticalAlignment = Alignment.CenterVertically
                        ) {
                            Text(
                                (if (store.settings.loopMode == "chapter") "章节循环" else "章节") +
                                    "•" +
                                    (play.chapters.getOrNull(chapterIndex)?.label
                                        ?.ifBlank { "第 ${chapterIndex + 1} 章" }
                                        ?: "第 ${chapterIndex + 1} 章"),
                                fontSize = 11.sp,
                                color = Color(0xFFB9BDF0),
                                maxLines = 1
                            )
                            Icon(
                                Icons.Default.KeyboardArrowDown,
                                "章节列表",
                                tint = Color(0xFFB9BDF0),
                                modifier = Modifier.size(14.dp)
                            )
                        }
                    }
                }
                if (hasVideo) {
                    IconButton(onClick = {
                        if (videoTrack != null && videoUri.isNotBlank()) {
                            // 视频自带声音，先暂停音频，关闭后再恢复，避免两条声音叠在一起
                            if (play.isPlaying) {
                                PlayerApi.act { it.toggle() }
                                resumeAfterVideo = true
                            }
                            showVideo = true
                        } else if (externalVideoUrl.isNotBlank()) {
                            if (play.isPlaying) PlayerApi.act { it.toggle() }
                            openExternalVideo(ctx, externalVideoUrl, externalVideo)
                        }
                    }) {
                        Icon(Icons.Default.PlayCircleOutline, "视频", tint = PlayerMuted)
                    }
                }
                Box {
                    IconButton(onClick = { showMore = true }) {
                        Icon(Icons.Default.MoreVert, "更多", tint = PlayerMuted)
                    }
                    DropdownMenu(
                        expanded = showMore,
                        onDismissRequest = { showMore = false }
                    ) {
                        if (audioTracks.size > 1) {
                            Text(
                                "音轨",
                                fontSize = 10.sp,
                                color = PlayerMuted,
                                modifier = Modifier.padding(horizontal = 16.dp, vertical = 6.dp)
                            )
                            audioTracks.forEach { t ->
                                DropdownMenuItem(
                                    text = {
                                        Text(
                                            (if (t.variant == store.settings.variant) "✓ " else "   ") +
                                                t.label.ifBlank { t.variant },
                                            fontSize = 13.sp
                                        )
                                    },
                                    onClick = {
                                        PlayerApi.act { it.setVariant(t.variant) }
                                        showMore = false
                                    }
                                )
                            }
                            HorizontalDivider()
                        }
                        if (subtitlePacks.size > 1) {
                            Text(
                                "字幕包",
                                fontSize = 10.sp,
                                color = PlayerMuted,
                                modifier = Modifier.padding(horizontal = 16.dp, vertical = 6.dp)
                            )
                            subtitlePacks.forEach { p ->
                                DropdownMenuItem(
                                    text = {
                                        Text(
                                            (if (p.id == selectedPackId) "✓ " else "   ") +
                                                p.label.ifBlank { p.id },
                                            fontSize = 13.sp
                                        )
                                    },
                                    onClick = {
                                        PlayerApi.act { it.setSubtitlePack(p.id) }
                                        showMore = false
                                    }
                                )
                            }
                            HorizontalDivider()
                        }
                        DropdownMenuItem(
                            text = { Text("缓存本课", fontSize = 13.sp) },
                            onClick = {
                                AppGraph.prefetch.cacheUnit(play.unitId, play.courseId)
                                showMore = false
                            }
                        )
                        DropdownMenuItem(
                            text = { Text("查看课程", fontSize = 13.sp) },
                            onClick = {
                                showMore = false
                                goToCourse(nav, play)
                            }
                        )
                        DropdownMenuItem(
                            text = { Text("精听模式（逐句卡片）", fontSize = 13.sp) },
                            onClick = {
                                showMore = false
                                if (play.segments.isEmpty()) {
                                    UiToast.show("这一课没有逐句字幕，无法进入精听")
                                } else {
                                    nav.go(Screen.Intensive)
                                }
                            }
                        )
                        DropdownMenuItem(
                            text = {
                                Text(
                                    "字幕偏移 ${SubtitleOffset.fmt(store.settings.subtitleOffsetMs)}",
                                    fontSize = 13.sp
                                )
                            },
                            onClick = {
                                showMore = false
                                showSubtitleOffset = true
                            }
                        )
                        DropdownMenuItem(
                            text = {
                                Text(
                                    "字幕显示 · ${subtitleDisplayLabel(store.settings.subtitleDisplay)}",
                                    fontSize = 13.sp
                                )
                            },
                            onClick = {
                                // 点一下循环：中英 → 英文 → 中文
                                val next = when (store.settings.subtitleDisplay) {
                                    "en" -> "zh"
                                    "zh" -> "both"
                                    else -> "en"
                                }
                                AppGraph.store.setSettings(
                                    store.settings.copy(subtitleDisplay = next)
                                )
                                showMore = false
                            }
                        )
                        HorizontalDivider()
                        DropdownMenuItem(
                            text = {
                                Text(
                                    (if (store.settings.secureScreen) "✓ " else "   ") +
                                        "禁止截屏（隐私模式）",
                                    fontSize = 13.sp
                                )
                            },
                            onClick = {
                                AppGraph.store.setSettings(
                                    store.settings.copy(secureScreen = !store.settings.secureScreen)
                                )
                                showMore = false
                            }
                        )
                        DropdownMenuItem(
                            text = { Text("播放设置", fontSize = 13.sp) },
                            onClick = {
                                showMore = false
                                nav.go(Screen.Settings)
                            }
                        )
                    }
                }
            }

            Box(
                Modifier
                    .weight(1f)
                    .fillMaxWidth()
                    .pointerInput(
                    play.unitId,
                    segments.size,
                    swipeThreshold,
                    swipeHasPrev,
                    swipeHasNext
                ) {
                        val velocityTracker = VelocityTracker()
                        detectHorizontalDragGestures(
                            onDragStart = {
                                velocityTracker.resetTracking()
                                dragX = 0f
                                swiping = true
                            },
                            onHorizontalDrag = { change, delta ->
                                change.consume()
                                velocityTracker.addPosition(change.uptimeMillis, change.position)
                                dragX = (dragX + delta).coerceIn(-swipeThreshold * 2f, swipeThreshold * 2f)
                            },
                            onDragEnd = {
                                val direction = resolveLessonSwipe(
                                    dragX,
                                    velocityTracker.calculateVelocity().x,
                                    swipeThreshold
                                )
                                swiping = false
                                dragX = 0f
                                if (direction != null) {
                                    val canSwitch = if (direction > 0) swipeHasNext else swipeHasPrev
                                    if (!canSwitch) {
                                        UiToast.show(if (direction > 0) "已经是最后一课" else "已经是第一课")
                                    } else {
                                        followCurrent = true
                                        PlayerApi.act {
                                            if (direction > 0) it.nextLesson() else it.prevLesson()
                                        }
                                    }
                                }
                            },
                            onDragCancel = {
                                swiping = false
                                dragX = 0f
                            }
                        )
                    },
                contentAlignment = Alignment.Center
            ) {
                if (play.buffering && segments.isEmpty()) {
                    Column(horizontalAlignment = Alignment.CenterHorizontally) {
                        CircularProgressIndicator(color = MaterialTheme.colorScheme.primary)
                        Spacer(Modifier.height(12.dp))
                        Text("正在加载…", fontSize = 12.sp, color = PlayerMuted)
                        Row {
                            TextButton(onClick = { PlayerApi.act { it.retryCurrent() } }) {
                                Text("重试", fontSize = 11.sp)
                            }
                            TextButton(onClick = { PlayerApi.act { it.skipNext() } }) {
                                Text("跳过", fontSize = 11.sp)
                            }
                        }
                    }
                } else if (segments.isEmpty()) {
                    Column(
                        horizontalAlignment = Alignment.CenterHorizontally,
                        modifier = Modifier.padding(horizontal = 24.dp)
                    ) {
                        Text(
                            if (play.subtitles == false) "整课播放" else "暂无字幕",
                            fontSize = 20.sp,
                            fontWeight = FontWeight.SemiBold,
                            color = PlayerInk
                        )
                        Spacer(Modifier.height(8.dp))
                        Text(
                            "无逐句字幕",
                            fontSize = 13.sp,
                            lineHeight = 20.sp,
                            color = PlayerMuted,
                            textAlign = TextAlign.Center
                        )
                    }
                } else {
                    LazyColumn(
                        state = listState,
                        modifier = Modifier
                            .fillMaxSize()
                            .graphicsLayer { translationX = dragX * 0.08f }
                    ) {
                        item {
                            Column(Modifier.padding(top = 4.dp, bottom = 12.dp)) {
                                Row(
                                    Modifier.fillMaxWidth(),
                                    verticalAlignment = Alignment.CenterVertically
                                ) {
                                    Text(
                                        if (granularity == "chapter") "章节正文" else "逐句正文",
                                        fontSize = 12.sp,
                                        fontWeight = FontWeight.SemiBold,
                                        color = PlayerInk
                                    )
                                }
                                Text(
                                    "${play.currentSeg + 1} / ${segments.size}",
                                    fontSize = 10.sp,
                                    color = PlayerMuted.copy(alpha = 0.75f),
                                    modifier = Modifier.padding(top = 4.dp)
                                )
                            }
                        }
                        itemsIndexed(
                            transcript,
                            key = { _, row ->
                                if (row.sentenceIndex >= 0) "s${row.sentenceIndex}"
                                else "p${row.chapter?.startSeg ?: row.startsChapter}"
                            }
                        ) { _, row ->
                            if (row.startsChapter) {
                                val number = play.chapters.indexOf(row.chapter) + 1
                                Text(
                                    "第 $number 章 · ${row.chapter?.count ?: 0} 句",
                                    fontSize = 10.sp,
                                    fontWeight = FontWeight.SemiBold,
                                    color = if (row.chapter?.contains(play.currentSeg) == true) {
                                        Color(0xFFB9BDF0)
                                    } else {
                                        PlayerMuted
                                    },
                                    modifier = Modifier.padding(top = 12.dp, bottom = 4.dp)
                                )
                                return@itemsIndexed
                            }
                            val i = row.sentenceIndex
                            if (i !in segments.indices) return@itemsIndexed
                            val s = segments[i]
                            val active = i == play.currentSeg
                            val activeChapter = row.chapter?.contains(play.currentSeg) == true
                            val bg by animateColorAsState(
                                targetValue = when {
                                    active -> Color(0xFF252B40)
                                    activeChapter -> Color(0xFF1C2334)
                                    else -> Color.Transparent
                                },
                                animationSpec = tween(180),
                                label = "seg-bg"
                            )
                            val fav = store.favorites.contains(Ref(play.unitId, i, play.courseId))
                            Box {
                                Row(
                                    Modifier
                                        .fillMaxWidth()
                                        .clip(RoundedCornerShape(16.dp))
                                        .background(bg)
                                        .combinedClickable(
                                            onClick = {
                                                followCurrent = true
                                                PlayerApi.act {
                                                    if (active) it.toggle() else it.playSegment(i)
                                                }
                                            },
                                            onLongClick = {
                                                haptics.performHapticFeedback(
                                                    HapticFeedbackType.LongPress
                                                )
                                                menuSeg = i
                                            }
                                        )
                                        .padding(
                                            horizontal = 14.dp,
                                            vertical = when {
                                                row.chapter == null -> 14.dp
                                                i == row.chapter.endSeg -> 14.dp
                                                else -> 4.dp
                                            }
                                        ),
                                    verticalAlignment = Alignment.Top
                                ) {
                                    val preciseTime = store.settings.preciseSubtitleTime
                                    Column(
                                        Modifier.width(if (preciseTime) 100.dp else 52.dp),
                                        horizontalAlignment = Alignment.Start
                                    ) {
                                        Text(
                                            "%02d".format(i + 1),
                                            fontSize = 11.sp,
                                            fontWeight = if (active) FontWeight.Bold else FontWeight.Normal,
                                            color = if (active) Color(0xFFB9BDF0) else PlayerMuted
                                        )
                                        Text(
                                            subtitleTimeLabel(s.startMs, s.endMs, preciseTime),
                                            fontSize = if (preciseTime) 8.sp else 9.sp,
                                            maxLines = 1,
                                            softWrap = false,
                                            color = PlayerMuted.copy(alpha = 0.65f),
                                            modifier = Modifier.padding(top = 3.dp)
                                        )
                                    }
                                    Column(Modifier.weight(1f)) {
                                        if (store.settings.subtitleDisplay != "zh") {
                                            Text(
                                                s.en,
                                                fontSize = if (active) 18.sp else 16.sp,
                                                lineHeight = if (active) 27.sp else 24.sp,
                                                fontWeight = if (active) FontWeight.SemiBold else FontWeight.Normal,
                                                color = if (active) PlayerInk else PlayerMuted
                                            )
                                        }
                                        if (store.settings.subtitleDisplay != "en" && s.zh.isNotBlank()) {
                                            Text(
                                                s.zh,
                                                fontSize = 13.sp,
                                                lineHeight = 20.sp,
                                                color = if (active) Color(0xFFB9BDF0)
                                                else PlayerMuted.copy(alpha = 0.65f),
                                                modifier = Modifier.padding(top = 5.dp)
                                            )
                                        }
                                    }
                                    if (fav) {
                                        Icon(
                                            Icons.Default.Favorite,
                                            "已收藏本句",
                                            tint = Color(0xFFB9BDF0),
                                            modifier = Modifier
                                                .padding(start = 6.dp, top = 3.dp)
                                                .size(14.dp)
                                        )
                                    }
                                }
                                DropdownMenu(
                                    expanded = menuSeg == i,
                                    onDismissRequest = { menuSeg = -1 }
                                ) {
                                    DropdownMenuItem(
                                        text = { Text("从此句播放") },
                                        onClick = {
                                            menuSeg = -1
                                            followCurrent = true
                                            PlayerApi.act { it.playSegment(i) }
                                        }
                                    )
                                    DropdownMenuItem(
                                        text = { Text("循环这一句") },
                                        onClick = {
                                            menuSeg = -1
                                            followCurrent = true
                                            PlayerApi.act {
                                                it.setLoopMode("sentence")
                                                it.playSegment(i)
                                            }
                                        }
                                    )
                                    DropdownMenuItem(
                                        text = { Text("本句设为 AB 复读") },
                                        onClick = {
                                            menuSeg = -1
                                            followCurrent = true
                                            PlayerApi.act {
                                                it.setAbRange(s.startMs, s.endMs)
                                                it.playSegment(i)
                                            }
                                            UiToast.show("已设置本句 AB 复读")
                                        }
                                    )
                                    DropdownMenuItem(
                                        text = { Text(if (fav) "取消收藏本句" else "收藏本句") },
                                        onClick = {
                                            menuSeg = -1
                                            if (play.unitId.isNotBlank()) {
                                                AppGraph.store.toggleFavorite(
                                                    Ref(play.unitId, i, play.courseId)
                                                )
                                            }
                                        }
                                    )
                                    DropdownMenuItem(
                                        text = { Text("复制原文") },
                                        onClick = {
                                            menuSeg = -1
                                            val cm = ctx.getSystemService(Context.CLIPBOARD_SERVICE)
                                                as? ClipboardManager
                                            cm?.setPrimaryClip(ClipData.newPlainText("Lingua", s.en))
                                            UiToast.show("已复制本句")
                                        }
                                    )
                                }
                            }
                        }
                        item { Spacer(Modifier.height(72.dp)) }
                    }
                }

                if (!followCurrent && segments.isNotEmpty()) {
                    Surface(
                        modifier = Modifier
                            .align(Alignment.BottomCenter)
                            .padding(bottom = 14.dp)
                            .clip(CircleShape)
                            .clickable { followCurrent = true },
                        shape = CircleShape,
                        color = Color(0xFFB9BDF0),
                        shadowElevation = 8.dp
                    ) {
                        Row(
                            Modifier.padding(horizontal = 14.dp, vertical = 9.dp),
                            verticalAlignment = Alignment.CenterVertically
                        ) {
                            Icon(
                                Icons.Default.KeyboardArrowDown,
                                null,
                                tint = Color(0xFF10121A),
                                modifier = Modifier.size(16.dp)
                            )
                            Spacer(Modifier.width(5.dp))
                            Text("回到当前句", fontSize = 11.sp, color = Color(0xFF10121A))
                        }
                    }
                }
                if (swiping && abs(dragX) > swipeThreshold * 0.55f) {
                    val direction = resolveLessonSwipe(dragX, 0f, swipeThreshold * 0.55f)
                    val canSwitch = if (dragX < 0f) swipeHasNext else swipeHasPrev
                    Surface(
                        modifier = Modifier.align(
                            if (dragX < 0) Alignment.CenterEnd else Alignment.CenterStart
                        ),
                        color = PlayerCard,
                        shape = RoundedCornerShape(12.dp)
                    ) {
                        Text(
                            when {
                                direction != null && canSwitch ->
                                    if (dragX < 0) "松开 · 下一课" else "松开 · 上一课"
                                dragX < 0 -> "已是最后一课"
                                else -> "已是第一课"
                            },
                            fontSize = 10.sp,
                            color = if (direction != null && canSwitch) {
                                Color(0xFFB9BDF0)
                            } else {
                                PlayerMuted
                            },
                            modifier = Modifier.padding(horizontal = 9.dp, vertical = 7.dp)
                        )
                    }
                }
            }

            val duration = play.durationMs
            val abOn = play.abStartMs >= 0L && play.abEndMs > play.abStartMs
            val hasTimeline = segments.isNotEmpty()
            val sentenceAction = store.settings.skipMode == "sentence" && hasTimeline
            val chapterAction = store.settings.skipMode == "chapter" && play.chapters.isNotEmpty()
            val prevLabel = if (chapterAction) "上一章" else if (sentenceAction) "上一句" else "上一课"
            val nextLabel = if (chapterAction) "下一章" else if (sentenceAction) "下一句" else "下一课"
            val explicitQueue = queueState.refs.isNotEmpty()
            val canRestartCurrent = current != null &&
                play.positionMs - current.startMs > 2_000L
            val prevSentence = play.currentSeg > 0 || canRestartCurrent
            val nextSentence = play.currentSeg < segments.lastIndex
            val unitIndex = currentUnit?.index
            val prevLesson = if (explicitQueue) {
                queuePos > 0
            } else {
                unitIndex != null && playingPkg.units.any { it.index < unitIndex }
            }
            val nextLesson = if (explicitQueue) {
                queuePos >= 0 && queuePos < queueRefs.lastIndex
            } else {
                unitIndex != null && playingPkg.units.any { it.index > unitIndex }
            }
            val canPrevShort = if (chapterAction) true else if (sentenceAction) prevSentence else prevLesson
            val canNextShort = if (chapterAction) true else if (sentenceAction) nextSentence else nextLesson
            val canPrevLong = if (sentenceAction) prevLesson else prevSentence
            val canNextLong = if (sentenceAction) nextLesson else nextSentence
            val prevEnabled = canPrevShort || (hasTimeline && canPrevLong)
            val nextEnabled = canNextShort || (hasTimeline && canNextLong)
            val noTimeline = !hasTimeline
            val repeat = store.settings.sentenceRepeat
            val loopShort = when (store.settings.loopMode) {
                "sentence" -> if (repeat > 0) "句×$repeat" else "单句"
                "chapter" -> if (repeat > 0) "章×$repeat" else "章节"
                "lesson" -> "单曲"
                "queue" -> "列表"
                else -> "循环"
            }
            Column(
                Modifier
                    .fillMaxWidth()
                    .clip(RoundedCornerShape(topStart = 24.dp, topEnd = 24.dp))
                    .background(PlayerCard)
                    .padding(horizontal = 16.dp, vertical = 8.dp)
            ) {
                LayeredProgress(
                    positionMs = if (dragging) (dragValue * duration).toLong() else play.positionMs,
                    durationMs = duration,
                    abStartMs = play.abStartMs,
                    abEndMs = play.abEndMs,
                    onSeekChange = {
                        dragging = true
                        dragValue = it
                    },
                    onSeekFinished = {
                        followCurrent = true
                        if (duration > 0L) {
                            PlayerApi.act { it.seekTo((dragValue * duration).toLong()) }
                        }
                        dragging = false
                    },
                    modifier = Modifier.fillMaxWidth()
                )
                if (abMode || abOn) {
                    val start = if (abMode) abDraft.start
                    else if (duration > 0L) (play.abStartMs.toFloat() / duration).coerceIn(0f, 1f)
                    else 0f
                    val end = if (abMode) abDraft.endInclusive
                    else if (duration > 0L) (play.abEndMs.toFloat() / duration).coerceIn(0f, 1f)
                    else 0f
                    Row(verticalAlignment = Alignment.CenterVertically) {
                        Text(
                            "AB 复读",
                            fontSize = 11.sp,
                            fontWeight = FontWeight.SemiBold,
                            color = Color(0xFFB9BDF0)
                        )
                        Spacer(Modifier.weight(1f))
                        MiniAction("重设本句", active = false) {
                            val range = initialAbRange(
                                play.positionMs, duration, current?.startMs, current?.endMs
                            )
                            if (range == null) {
                                UiToast.show("音频时长尚未就绪")
                            } else {
                                PlayerApi.act { it.setAbRange(range.first, range.last) }
                            }
                        }
                        MiniAction("退出", active = false) {
                            PlayerApi.act { it.clearAbRange() }
                            abMode = false
                            UiToast.show("A-B 区间已清除")
                        }
                    }
                    RangeSlider(
                        value = start.coerceAtMost(end)..end.coerceAtLeast(start),
                        onValueChange = {
                            abMode = true
                            abDraft = it
                        },
                        onValueChangeFinished = {
                            PlayerApi.act {
                                it.setAbRange(
                                    (abDraft.start * duration).toLong(),
                                    (abDraft.endInclusive * duration).toLong()
                                )
                            }
                            abMode = false
                        },
                        colors = SliderDefaults.colors(
                            thumbColor = MaterialTheme.colorScheme.primary,
                            activeTrackColor = MaterialTheme.colorScheme.primary,
                            inactiveTrackColor = Color(0xFF30364A)
                        ),
                        modifier = Modifier.fillMaxWidth()
                    )
                    Row(Modifier.fillMaxWidth()) {
                        Text(
                            "A ${fmt((start * duration).toLong())}",
                            fontSize = 10.sp,
                            color = Color(0xFFB9BDF0)
                        )
                        Spacer(Modifier.weight(1f))
                        Text(
                            "B ${fmt((end * duration).toLong())}",
                            fontSize = 10.sp,
                            color = Color(0xFFB9BDF0)
                        )
                    }
                }
                Row(
                    Modifier.fillMaxWidth(),
                    verticalAlignment = Alignment.CenterVertically
                ) {
                    Text(
                        fmt(if (dragging) (dragValue * duration).toLong() else play.positionMs),
                        fontSize = 11.sp,
                        color = if (dragging) Color(0xFFB9BDF0) else PlayerMuted
                    )
                    Spacer(Modifier.weight(1f))
                    MiniAction(
                        sleepLabel(play),
                        active = play.sleepRemainMs > 0L || play.sleepAtUnitEnd
                    ) { showSleep = true }
                    Spacer(Modifier.weight(1f))
                    Text(fmt(play.durationMs), fontSize = 11.sp, color = PlayerMuted)
                }

                Row(
                    Modifier
                        .fillMaxWidth()
                        .padding(top = 4.dp),
                    verticalAlignment = Alignment.CenterVertically,
                    horizontalArrangement = Arrangement.SpaceEvenly
                ) {
                    ControlIcon(
                        Icons.Default.SkipPrevious,
                        prevLabel,
                        label = prevLabel,
                        enabled = prevEnabled,
                        onClick = {
                            if (!canPrevShort) {
                                UiToast.show(if (sentenceAction) "已经是第一句" else "已经是第一课")
                            } else {
                                followCurrent = true
                                PlayerApi.act { it.skipPrev() }
                            }
                        },
                        onLongClick = {
                            if (hasTimeline) {
                                haptics.performHapticFeedback(HapticFeedbackType.LongPress)
                                if (canPrevLong) {
                                    followCurrent = true
                                    PlayerApi.act { it.skipPrev(forceLesson = true) }
                                } else {
                                    UiToast.show(if (sentenceAction) "已经是第一课" else "已经是第一句")
                                }
                            }
                        }
                    )
                    HoldDragPicker(
                        options = SKIP_OPTIONS,
                        currentKey = store.settings.skipMode,
                        onPick = { setSkipMode(it) }
                    ) { focusLabel ->
                        Box(
                            Modifier
                                .size(64.dp)
                                .clip(CircleShape)
                                .background(MaterialTheme.colorScheme.primary)
                                .clickable { PlayerApi.act { it.toggle() } },
                            contentAlignment = Alignment.Center
                        ) {
                            when {
                                focusLabel != null -> Text(
                                    focusLabel,
                                    fontSize = 22.sp,
                                    fontWeight = FontWeight.Bold,
                                    color = Color(0xFF10121A)
                                )
                                play.buffering -> CircularProgressIndicator(
                                    color = Color(0xFF10121A),
                                    modifier = Modifier.size(24.dp)
                                )
                                else -> Icon(
                                    if (play.isPlaying) Icons.Default.Pause else Icons.Default.PlayArrow,
                                    if (play.isPlaying) "暂停" else "播放",
                                    tint = Color(0xFF10121A),
                                    modifier = Modifier.size(32.dp)
                                )
                            }
                        }
                    }
                    ControlIcon(
                        Icons.Default.SkipNext,
                        nextLabel,
                        label = nextLabel,
                        enabled = nextEnabled,
                        onClick = {
                            if (!canNextShort) {
                                UiToast.show(if (sentenceAction) "已经是最后一句" else "已经是最后一课")
                            } else {
                                followCurrent = true
                                PlayerApi.act { it.skipNext() }
                            }
                        },
                        onLongClick = {
                            if (hasTimeline) {
                                haptics.performHapticFeedback(HapticFeedbackType.LongPress)
                                if (canNextLong) {
                                    followCurrent = true
                                    PlayerApi.act { it.skipNext(forceLesson = true) }
                                } else {
                                    UiToast.show(if (sentenceAction) "已经是最后一课" else "已经是最后一句")
                                }
                            }
                        }
                    )
                }
                if (play.boundary != null && store.settings.loopMode != "queue") {
                    Spacer(Modifier.height(6.dp))
                    Row(
                        Modifier
                            .fillMaxWidth()
                            .clip(RoundedCornerShape(12.dp))
                            .background(Color(0xFF2A2130))
                            .padding(horizontal = 12.dp, vertical = 8.dp),
                        verticalAlignment = Alignment.CenterVertically
                    ) {
                        Text(
                            if (play.boundary == "first") "已经是第一条" else "已经是最后一条",
                            fontSize = 11.sp,
                            color = Color(0xFFFFE0A3),
                            modifier = Modifier.weight(1f)
                        )
                        TextButton(onClick = {
                            PlayerApi.act {
                                if (queueState.refs.isNotEmpty()) it.restartQueue() else it.restartCourse()
                            }
                        }) { Text(if (queueState.refs.isNotEmpty()) "回到第一条" else "回到第一课", fontSize = 10.sp) }
                        TextButton(onClick = { showQueue = true }) {
                            Text("打开播放列表", fontSize = 10.sp)
                        }
                    }
                }

                Row(
                    Modifier
                        .fillMaxWidth()
                        .padding(top = 4.dp),
                    verticalAlignment = Alignment.CenterVertically,
                    horizontalArrangement = Arrangement.SpaceEvenly
                ) {
                    ToolChip(
                        Icons.AutoMirrored.Filled.PlaylistPlay,
                        "队列 ${(queuePos + 1).coerceAtLeast(1)}/${queueRefs.size}",
                        active = false
                    ) { showQueue = true }
                    ToolChip(
                        Icons.Default.Speed,
                        fmtSpeed(store.settings.speed),
                        active = store.settings.speed != 1.0f
                    ) { showSpeed = true }
                    val favRef = Ref(play.unitId, play.currentSeg, play.courseId)
                    val fav = store.favorites.contains(favRef)
                    ToolChip(
                        if (fav) Icons.Default.Favorite else Icons.Default.FavoriteBorder,
                        if (fav) "已收藏" else "收藏",
                        active = fav
                    ) {
                        if (play.unitId.isNotBlank()) AppGraph.store.toggleFavorite(favRef)
                    }
                    ToolChip(
                        Icons.Default.MoreVert,
                        "听法：${
                            listenModeLabel(
                                store.settings.loopMode,
                                store.settings.sentenceMode,
                                abOn
                            )
                        }",
                        active = store.settings.loopMode != "off" || store.settings.sentenceMode || abOn
                    ) { showListen = true }
                }
            }
        }

        if (showSleep) {
            SleepDialog(
                play = play,
                onPickMinutes = { m -> PlayerApi.act { it.setSleepMinutes(m) } },
                onPickUnitEnd = { PlayerApi.act { it.setSleepAtUnitEnd() } },
                onClear = { PlayerApi.act { it.clearSleep() } },
                onClose = { showSleep = false }
            )
        }

        if (showSpeed) {
            PlayerSpeedSheet(
                current = store.settings.speed,
                onPick = { v -> PlayerApi.act { svc -> svc.setSpeed(v) } },
                onClose = { showSpeed = false }
            )
        }

        if (showListen) {
            val previous = listenModeLabel(
                store.settings.loopMode, store.settings.sentenceMode,
                play.abStartMs >= 0L && play.abEndMs > play.abStartMs
            )
            ListenDialog(
                current = listenModeKey(store.settings.loopMode, store.settings.sentenceMode),
                abOn = play.abStartMs >= 0L && play.abEndMs > play.abStartMs,
                repeat = store.settings.sentenceRepeat,
                hasTimeline = segments.isNotEmpty(),
                onPick = { key ->
                    val picked = listenDisplayName(key)
                    if (picked != previous) {
                        UiToast.show("已切到「$picked」，自动关闭「$previous」")
                    }
                    when (key) {
                        "order" -> PlayerApi.act {
                            it.setLoopMode("off")
                            it.setSentenceMode(false)
                            it.clearAbRange()
                        }
                        "list" -> PlayerApi.act {
                            it.setSentenceMode(false)
                            it.clearAbRange()
                            it.setLoopMode("queue")
                        }
                        "lesson" -> PlayerApi.act {
                            it.setSentenceMode(false)
                            it.clearAbRange()
                            it.setLoopMode("lesson")
                        }
                        "sentence" -> PlayerApi.act {
                            it.setSentenceMode(false)
                            it.clearAbRange()
                            it.setLoopMode("sentence")
                        }
                        "chapter" -> PlayerApi.act {
                            it.setSentenceMode(false)
                            it.clearAbRange()
                            it.setLoopMode("chapter")
                        }
                        "pause" -> PlayerApi.act {
                            it.setLoopMode("off")
                            it.clearAbRange()
                            it.setSentenceMode(true)
                        }
                        "ab" -> {
                            val dur = play.durationMs
                            val cur = play.segments.getOrNull(play.currentSeg)
                            val range = initialAbRange(play.positionMs, dur, cur?.startMs, cur?.endMs)
                            if (range == null) {
                                UiToast.show("音频时长尚未就绪")
                            } else {
                                abDraft = (range.first.toFloat() / dur)..(range.last.toFloat() / dur)
                                abMode = true
                                followCurrent = true
                                PlayerApi.act { it.setAbRange(range.first, range.last) }
                            }
                        }
                    }
                    showListen = false
                },
                onRepeat = { n -> PlayerApi.act { it.setSentenceRepeat(n) } },
                onClose = { showListen = false }
            )
        }

        if (showSubtitleOffset) {
            PlayerSubtitleSheet(
                current = store.settings.subtitleOffsetMs,
                onNudge = { steps -> PlayerApi.act { it.nudgeSubtitleOffset(steps) } },
                onReset = { PlayerApi.act { it.setSubtitleOffset(0) } },
                onClose = { showSubtitleOffset = false }
            )
        }

        if (showQueue) {
            QueueDialog(
                title = queueState.label.ifBlank { playingPkg.title },
                refs = queueRefs,
                stages = queueState.stages,
                plan = store.plan,
                position = queuePos,
                currentUnitId = play.unitId,
                currentCourseId = play.courseId,
                invalid = queueState.invalid,
                retry = queueState.retry,
                onPick = { idx ->
                    showQueue = false
                    if (queueState.refs.isNotEmpty()) {
                        PlayerApi.act { it.playQueueIndex(idx) }
                    } else {
                        queueRefs.getOrNull(idx)?.let { r ->
                            PlayerApi.act { it.playFrom(r.courseId, r.unitId, 0) }
                        }
                    }
                },
                onRetry = { idx -> PlayerApi.act { it.playQueueIndex(idx) } },
                onSkip = { _ -> PlayerApi.act { it.skipNext() } },
                onRemove = { idx -> PlayerApi.act { it.removeFromQueue(idx) } },
                onClose = { showQueue = false }
            )
        }

        if (showVideo && videoTrack != null && videoUri.isNotBlank()) {
            VideoDialog(
                url = videoUri,
                title = play.unitTitle,
                onClose = {
                    showVideo = false
                    if (resumeAfterVideo) {
                        PlayerApi.act { it.toggle() }
                        resumeAfterVideo = false
                    }
                }
            )
        }

        if (showChapters && play.chapters.isNotEmpty()) {
            PlayerChapterSheet(
                chapters = play.chapters,
                segments = segments,
                currentSeg = play.currentSeg,
                loopChapter = store.settings.loopMode == "chapter",
                onPick = { index -> PlayerApi.act { it.jumpToChapter(index) } },
                onToggleLoop = { index ->
                    val target = play.chapters.getOrNull(index)
                    val alreadyLooping = store.settings.loopMode == "chapter" &&
                        target?.contains(play.currentSeg) == true
                    PlayerApi.act { svc ->
                        if (alreadyLooping) {
                            svc.setLoopMode("off")
                        } else {
                            svc.setLoopMode("chapter")
                            svc.jumpToChapter(index)
                        }
                    }
                },
                onClose = { showChapters = false }
            )
        }
    }
}

@Composable
private fun LoopDialog(
    current: String,
    hasTimeline: Boolean,
    repeat: Int,
    onPick: (String) -> Unit,
    onRepeatSettings: () -> Unit,
    onClose: () -> Unit
) {
    val options = buildList<Triple<String, String, String?>> {
        add(Triple("off", "顺序播放", "播完后继续播放列表"))
        if (hasTimeline) {
            add(Triple("sentence", "单句循环", "反复听当前句，再手动切句"))
            add(Triple("chapter", "章节循环", null))
        }
        add(Triple("lesson", "单曲循环", "当前这一课播完后从头再来"))
        add(Triple("queue", "列表循环", "整个播放列表循环播放"))
    }
    PlayerBottomSheet(
        title = "循环模式",
        subtitle = "当前：${loopModeLabel(current, repeat)}",
        onClose = onClose
    ) {
        options.forEach { (mode, title, desc) ->
            Row(
                Modifier
                    .fillMaxWidth()
                    .padding(bottom = 8.dp)
                    .clip(RoundedCornerShape(14.dp))
                    .background(if (mode == current) Color(0xFF262C42) else Color(0xFF1A1F2D))
                    .clickable { onPick(mode) }
                    .padding(horizontal = 14.dp, vertical = 12.dp),
                verticalAlignment = Alignment.CenterVertically
            ) {
                Column(Modifier.weight(1f)) {
                    Text(title, fontSize = 14.sp, color = PlayerInk)
                    if (desc != null) {
                        Text(
                            desc,
                            fontSize = 10.sp,
                            color = PlayerMuted,
                            modifier = Modifier.padding(top = 2.dp)
                        )
                    }
                }
                if (mode == current) {
                    Icon(
                        Icons.Default.Check,
                        "当前模式",
                        tint = Color(0xFFB9BDF0),
                        modifier = Modifier.size(18.dp)
                    )
                }
            }
        }
        if (current == "sentence" || current == "chapter") {
            TextButton(
                onClick = onRepeatSettings,
                modifier = Modifier.fillMaxWidth().padding(top = 4.dp)
            ) {
                Text("重复次数 · " + (if (repeat > 0) "$repeat 遍" else "不限次数"))
            }
        }
    }
}

internal fun subtitleDisplayLabel(mode: String): String = when (mode) {
    "en" -> "英文"
    "zh" -> "中文"
    else -> "中英"
}

internal fun listenModeKey(loopMode: String, sentenceMode: Boolean): String = when {
    loopMode == "lesson" -> "lesson"
    sentenceMode -> "pause"
    loopMode == "queue" -> "list"
    loopMode == "sentence" -> "sentence"
    loopMode == "chapter" -> "chapter"
    else -> "order"
}

internal fun listenDisplayName(key: String): String = when (key) {
    "list" -> "列表循环"
    "lesson" -> "单曲循环"
    "sentence" -> "单句循环"
    "chapter" -> "章节循环"
    "pause" -> "逐句暂停"
    "ab" -> "AB 复读"
    else -> "顺序播放"
}

private fun listenModeLabel(loopMode: String, sentenceMode: Boolean, abOn: Boolean): String =
    if (abOn) "AB 复读" else listenDisplayName(listenModeKey(loopMode, sentenceMode))

@Composable
private fun ListenDialog(
    current: String,
    abOn: Boolean,
    repeat: Int,
    hasTimeline: Boolean,
    onPick: (String) -> Unit,
    onRepeat: (Int) -> Unit,
    onClose: () -> Unit
) {
    val active = if (abOn) "ab" else current
    val options = listOf<Triple<String, String, String?>>(
        Triple("order", "顺序播放", "播完进入队列下一条"),
        Triple("list", "列表循环", "播完最后一条回到第一条"),
        Triple("lesson", "单曲循环", "当前这一课播完从头再来"),
        Triple("sentence", "单句循环", "反复听当前句"),
        Triple("chapter", "章节循环", "按大章重复"),
        Triple("pause", "逐句暂停", null),
        Triple("ab", "AB 复读", "自定义区间反复听")
    )
    PlayerBottomSheet(
        title = "听法",
        onClose = onClose
    ) {
        options.forEach { (key, title, desc) ->
            val enabled = hasTimeline || key == "order" || key == "list" || key == "lesson"
            Row(
                Modifier
                    .fillMaxWidth()
                    .padding(bottom = 8.dp)
                    .clip(RoundedCornerShape(14.dp))
                    .background(if (key == active) Color(0xFF262C42) else Color(0xFF1A1F2D))
                    .clickable(enabled = enabled) { onPick(key) }
                    .padding(horizontal = 14.dp, vertical = 12.dp),
                verticalAlignment = Alignment.CenterVertically
            ) {
                Column(Modifier.weight(1f)) {
                    Text(
                        title,
                        fontSize = 14.sp,
                        color = if (enabled) PlayerInk else PlayerMuted
                    )
                    if (desc != null) {
                        Text(desc, fontSize = 10.sp, color = PlayerMuted, modifier = Modifier.padding(top = 2.dp))
                    }
                }
                if (key == active) {
                    Icon(
                        Icons.Default.Check,
                        "当前听法",
                        tint = Color(0xFFB9BDF0),
                        modifier = Modifier.size(18.dp)
                    )
                }
            }
        }
        Spacer(Modifier.height(4.dp))
        Text("每句 / 每章听几遍", fontSize = 12.sp, color = PlayerInk)
        Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.spacedBy(6.dp)) {
            listOf(0, 2, 3, 5, 10).forEach { n ->
                TextButton(
                    onClick = { onRepeat(n) },
                    modifier = Modifier
                        .clip(RoundedCornerShape(999.dp))
                        .background(if (n == repeat) Color(0xFF262C42) else Color(0xFF1A1F2D))
                ) {
                    Text(if (n == 0) "不限" else "$n 遍", fontSize = 11.sp)
                }
            }
        }
    }
}

private fun loopModeLabel(mode: String, repeat: Int): String = when (mode) {
    "sentence" -> if (repeat > 0) "单句 $repeat 遍" else "单句循环"
    "chapter" -> if (repeat > 0) "章节 $repeat 遍" else "章节循环"
    "lesson" -> "单曲循环"
    "queue" -> "列表循环"
    else -> "顺序播放"
}

/** 跳到该课所在的课程教材页（标题与「更多 → 查看课程」都走这里）。 */
private fun goToCourse(nav: NavState, play: PlayState) {
    // 让教材库翻到这节课所在的书；不改变正在播放的课程
    if (play.courseId.isNotBlank()) AppGraph.store.setActiveCourse(play.courseId)
    if (play.courseId.isNotBlank()) nav.goPlaylistDetail("course-${play.courseId}")
    else nav.go(Screen.Library)
}

/** 单句 / 章节循环的「读几遍」。 */
@Composable
private fun RepeatDialog(
    current: Int,
    chapter: Boolean,
    onPick: (Int) -> Unit,
    onClose: () -> Unit
) {
    val unit = if (chapter) "章" else "句"
    val options = listOf(
        0 to "不限次数",
        2 to "2 遍",
        3 to "3 遍",
        5 to "5 遍",
        10 to "10 遍"
    )
    PlayerBottomSheet(
        title = "每${unit}读几遍",
        onClose = onClose
    ) {
        options.forEach { (n, label) ->
            Row(
                Modifier
                    .fillMaxWidth()
                    .padding(bottom = 8.dp)
                    .clip(RoundedCornerShape(14.dp))
                    .background(if (n == current) Color(0xFF262C42) else Color(0xFF1A1F2D))
                    .clickable { onPick(n); onClose() }
                    .padding(horizontal = 14.dp, vertical = 13.dp),
                verticalAlignment = Alignment.CenterVertically
            ) {
                Text(label, fontSize = 14.sp, color = PlayerInk, modifier = Modifier.weight(1f))
                if (n == current) {
                    Icon(
                        Icons.Default.Check,
                        null,
                        tint = Color(0xFFB9BDF0),
                        modifier = Modifier.size(18.dp)
                    )
                }
            }
        }
    }
}

@OptIn(ExperimentalFoundationApi::class)
@Composable
private fun ControlIcon(
    icon: androidx.compose.ui.graphics.vector.ImageVector,
    desc: String,
    label: String? = null,
    enabled: Boolean = true,
    onClick: () -> Unit,
    onLongClick: (() -> Unit)? = null
) {
    Column(
        horizontalAlignment = Alignment.CenterHorizontally,
        verticalArrangement = Arrangement.Center,
        modifier = Modifier
            .width(76.dp)
            .height(58.dp)
            .clip(RoundedCornerShape(16.dp))
            .combinedClickable(
                enabled = enabled,
                onClick = onClick,
                onLongClick = onLongClick
            )
    ) {
        val tint = if (enabled) PlayerInk else PlayerMuted.copy(alpha = 0.35f)
        Icon(icon, desc, tint = tint, modifier = Modifier.size(30.dp))
        if (label != null) {
            Spacer(Modifier.height(2.dp))
            Text(
                label,
                fontSize = 9.sp,
                color = if (enabled) PlayerMuted else PlayerMuted.copy(alpha = 0.35f),
                maxLines = 1
            )
        }
    }
}

/** 播放列表专用弹层：不使用 Material3 ModalBottomSheet，避免它把列表手势当成整块下拉收起。 */
@Composable
private fun QueueSheet(
    title: String,
    subtitle: String?,
    onClose: () -> Unit,
    content: @Composable ColumnScope.() -> Unit
) {
    val density = LocalDensity.current
    Dialog(
        onDismissRequest = onClose,
        properties = DialogProperties(usePlatformDefaultWidth = false)
    ) {
        Box(Modifier.fillMaxSize()) {
            Box(
                Modifier
                    .fillMaxSize()
                    .background(Color.Black.copy(alpha = 0.62f))
                    .clickable(onClick = onClose)
            )
            Column(
                Modifier
                    .align(Alignment.BottomCenter)
                    .fillMaxWidth()
                    .clip(RoundedCornerShape(topStart = 24.dp, topEnd = 24.dp))
                    .background(Color(0xFF141824))
                    .padding(bottom = 24.dp)
            ) {
                Box(
                    Modifier
                        .fillMaxWidth()
                        .height(28.dp)
                        .pointerInput(onClose) {
                            var total = 0f
                            detectVerticalDragGestures(
                                onVerticalDrag = { change, dy ->
                                    change.consume()
                                    if (dy > 0f) total += dy
                                },
                                onDragEnd = {
                                    if (total > with(density) { 100.dp.toPx() }) onClose()
                                    total = 0f
                                }
                            )
                        },
                    contentAlignment = Alignment.Center
                ) {
                    Box(
                        Modifier
                            .size(width = 36.dp, height = 4.dp)
                            .clip(RoundedCornerShape(2.dp))
                            .background(PlayerMuted.copy(alpha = 0.55f))
                    )
                }
                Column(
                    Modifier
                        .fillMaxWidth()
                        .padding(horizontal = 20.dp)
                ) {
                    Text(title, fontSize = 20.sp, fontWeight = FontWeight.SemiBold, color = PlayerInk)
                    if (subtitle != null) {
                        Text(
                            subtitle,
                            fontSize = 11.sp,
                            lineHeight = 17.sp,
                            color = PlayerMuted,
                            modifier = Modifier.padding(top = 4.dp)
                        )
                    }
                    Spacer(Modifier.height(12.dp))
                    content()
                }
            }
        }
    }
}

/** 播放列表行尾的紧凑操作，避免 TextButton 的 40dp 默认高度把行撑高。 */
@Composable
private fun QueueAction(text: String, onClick: () -> Unit) {
    Text(
        text,
        fontSize = 10.sp,
        color = PlayerMuted,
        modifier = Modifier
            .heightIn(min = 22.dp)
            .clip(RoundedCornerShape(6.dp))
            .clickable(onClick = onClick)
            .padding(horizontal = 6.dp, vertical = 3.dp)
    )
}

/** 播放列表：有队列就列队列，没有就列当前课程。 */
@Composable
private fun QueueDialog(
    title: String,
    refs: List<Ref>,
    stages: List<Int>,
    plan: Plan?,
    position: Int,
    currentUnitId: String,
    currentCourseId: String,
    invalid: Map<Int, String>,
    retry: Set<Int>,
    onPick: (Int) -> Unit,
    onRetry: (Int) -> Unit,
    onSkip: (Int) -> Unit,
    onRemove: (Int) -> Unit,
    onClose: () -> Unit
) {
    QueueSheet(
        title = "播放列表",
        subtitle = "$title · ${refs.size} 项" +
            if (position >= 0) " · 第 ${position + 1} 项" else "",
        onClose = onClose
    ) {
            LazyColumn(
                Modifier
                    .fillMaxHeight(0.70f)
                    .heightIn(max = 600.dp)
            ) {
                // 同一课可能以不同句出现在队列里，key 必须带上角标与序号
                itemsIndexed(refs, key = { i, r -> "${r.courseId}-${r.unitId}-${r.seg}-$i" }) { i, r ->
                    val (courseTitle, unitTitle) = AppGraph.registry.describe(r.courseId, r.unitId)
                    // 不同课程可能有同名单元，必须课程 + 单元一起比，否则会误标「正在播放」
                    val active = r.unitId == currentUnitId && r.courseId == currentCourseId
                    val stage = stages.getOrNull(i) ?: -1
                    val learned = stage >= 0 &&
                        plan?.isDone(r.courseId, r.unitId, stage) == true
                    val invalidReason = invalid[i]
                    Row(
                        Modifier
                            .fillMaxWidth()
                            .clip(RoundedCornerShape(10.dp))
                            .background(
                                if (invalidReason != null) Color(0xFF241C22)
                                else if (active) Color(0xFF262C42) else Color(0xFF1A1F2D)
                            )
                            .clickable { onPick(i) }
                            .padding(horizontal = 10.dp, vertical = 5.dp),
                        verticalAlignment = Alignment.CenterVertically
                    ) {
                        Text(
                            "%02d".format(i + 1),
                            fontSize = 10.sp,
                            color = if (active) Color(0xFFB9BDF0) else PlayerMuted,
                            modifier = Modifier.width(26.dp)
                        )
                        Column(Modifier.weight(1f)) {
                            Text(
                                unitTitle,
                                fontSize = 13.sp,
                                color = if (active) PlayerInk else PlayerMuted,
                                fontWeight = if (active) FontWeight.SemiBold else FontWeight.Normal,
                                maxLines = 1
                            )
                            Text(
                                courseTitle,
                                fontSize = 10.sp,
                                color = PlayerMuted,
                                maxLines = 1
                            )
                            if (invalidReason != null) {
                                Text(
                                    invalidReason,
                                    fontSize = 10.sp,
                                    color = Color(0xFFFF9E93),
                                    maxLines = 1
                                )
                            } else if (i in retry) {
                                Text("稍后重试", fontSize = 10.sp, color = Color(0xFFFFE0A3))
                            }
                        }
                        when {
                            invalidReason != null -> QueueAction("重试") { onRetry(i) }
                            active -> Icon(
                                Icons.Default.PlayArrow,
                                "正在播放",
                                tint = Color(0xFFB9BDF0),
                                modifier = Modifier.size(15.dp)
                            )
                            learned -> Row(verticalAlignment = Alignment.CenterVertically) {
                                Icon(
                                    Icons.Default.Check,
                                    null,
                                    tint = PlayerMuted,
                                    modifier = Modifier.size(13.dp)
                                )
                                Spacer(Modifier.width(3.dp))
                                Text("已学习", fontSize = 10.sp, color = PlayerMuted)
                            }
                        }
                        Column(horizontalAlignment = Alignment.End) {
                            QueueAction("跳过") { onSkip(i) }
                            Spacer(Modifier.height(2.dp))
                            QueueAction("移出") { onRemove(i) }
                        }
                    }
                }
            }
    }
}

@OptIn(ExperimentalFoundationApi::class)
@Composable
private fun ToolChip(
    icon: androidx.compose.ui.graphics.vector.ImageVector,
    label: String,
    active: Boolean,
    enabled: Boolean = true,
    onLongClick: (() -> Unit)? = null,
    onClick: () -> Unit
) {
    val tint = when {
        !enabled -> PlayerMuted.copy(alpha = 0.35f)
        active -> Color(0xFFB9BDF0)
        else -> PlayerMuted
    }
    Row(
        Modifier
            .height(44.dp)
            .clip(RoundedCornerShape(12.dp))
            .background(if (active) Color(0xFF262C42) else Color.Transparent)
            .combinedClickable(
                enabled = enabled,
                onClick = onClick,
                onLongClick = onLongClick
            )
            .padding(horizontal = 8.dp),
        verticalAlignment = Alignment.CenterVertically
    ) {
        Icon(icon, null, tint = tint, modifier = Modifier.size(15.dp))
        Spacer(Modifier.width(3.dp))
        Text(label, fontSize = 10.sp, color = tint, maxLines = 1)
    }
}

@Composable
private fun LayeredProgress(
    positionMs: Long,
    durationMs: Long,
    abStartMs: Long,
    abEndMs: Long,
    onSeekChange: (Float) -> Unit,
    onSeekFinished: () -> Unit,
    modifier: Modifier = Modifier
) {
    val fraction = if (durationMs > 0L) {
        (positionMs.toFloat() / durationMs.toFloat()).coerceIn(0f, 1f)
    } else 0f
    val layers = abProgressFractions(positionMs, durationMs, abStartMs, abEndMs)
    val trackColor = Color(0xFF30364A)
    val playedColor = MaterialTheme.colorScheme.primary
    val trackShape = RoundedCornerShape(999.dp)

    BoxWithConstraints(modifier.fillMaxWidth().height(36.dp)) {
        val width = maxWidth
        Box(
            Modifier
                .align(Alignment.Center)
                .fillMaxWidth()
                .height(4.dp)
                .clip(trackShape)
                .background(trackColor)
        )
        Box(
            Modifier
                .align(Alignment.CenterStart)
                .fillMaxWidth(fraction)
                .height(4.dp)
                .clip(trackShape)
                .background(playedColor)
        )
        if (layers != null) {
            val rangeWidth = width * (layers.end - layers.start)
            Box(
                Modifier
                    .align(Alignment.CenterStart)
                    .offset(x = width * layers.start)
                    .width(rangeWidth)
                    .height(4.dp)
                    .clip(trackShape)
                    .background(Color(0x33EF4444))
            )
            Box(
                Modifier
                    .align(Alignment.CenterStart)
                    .offset(x = width * layers.start)
                    .width(rangeWidth * layers.played)
                    .height(4.dp)
                    .clip(trackShape)
                    .background(Color(0xFFEF4444))
            )
        }
        Slider(
            value = fraction,
            enabled = durationMs > 0L,
            onValueChange = onSeekChange,
            onValueChangeFinished = onSeekFinished,
            colors = SliderDefaults.colors(
                thumbColor = playedColor,
                activeTrackColor = Color.Transparent,
                inactiveTrackColor = Color.Transparent
            ),
            modifier = Modifier.fillMaxSize()
        )
        if (layers != null) {
            listOf("A" to layers.start, "B" to layers.end).forEach { (label, position) ->
                Box(
                    Modifier
                        .align(Alignment.CenterStart)
                        .offset(x = width * position - 7.dp)
                        .size(14.dp)
                        .clip(RoundedCornerShape(3.dp))
                        .background(Color(0xFFB91C1C)),
                    contentAlignment = Alignment.Center
                ) {
                    Text(
                        label,
                        color = Color.White,
                        fontSize = 8.sp,
                        fontWeight = FontWeight.Bold,
                        textAlign = TextAlign.Center
                    )
                }
            }
        }
    }
}

private fun fmt(ms: Long): String {
    val total = (ms / 1000).coerceAtLeast(0)
    return "%02d:%02d".format(total / 60, total % 60)
}

/** 进度条下面那排小按钮（A-B / 定时）。 */
@Composable
private fun MiniAction(label: String, active: Boolean, onClick: () -> Unit) {
    Text(
        label,
        fontSize = 10.sp,
        color = if (active) Color(0xFFB9BDF0) else PlayerMuted,
        modifier = Modifier
            .clip(RoundedCornerShape(999.dp))
            .background(if (active) Color(0xFF262C42) else Color.Transparent)
            .clickable(onClick = onClick)
            .padding(horizontal = 10.dp, vertical = 8.dp)
    )
}

private fun sleepLabel(play: PlayState): String = when {
    play.sleepAtUnitEnd -> "本课完停"
    play.sleepRemainMs > 0L -> fmt(play.sleepRemainMs)
    else -> "定时"
}

@Composable
private fun SleepDialog(
    play: PlayState,
    onPickMinutes: (Int) -> Unit,
    onPickUnitEnd: () -> Unit,
    onClear: () -> Unit,
    onClose: () -> Unit
) {
    val active = play.sleepRemainMs > 0L || play.sleepAtUnitEnd
    PlayerBottomSheet(
        title = "定时关闭",
        subtitle = when {
            play.sleepAtUnitEnd -> "本课播完后停止"
            play.sleepRemainMs > 0L -> "还有 ${fmt(play.sleepRemainMs)} 停止播放"
            else -> null
        },
        onClose = onClose
    ) {
        listOf(15, 30, 45, 60, 90).chunked(2).forEach { row ->
            Row(
                Modifier.fillMaxWidth().padding(bottom = 8.dp),
                horizontalArrangement = Arrangement.spacedBy(8.dp)
            ) {
                row.forEach { m ->
                    Box(
                        Modifier
                            .weight(1f)
                            .height(48.dp)
                            .clip(RoundedCornerShape(14.dp))
                            .background(Color(0xFF22273A))
                            .clickable { onPickMinutes(m); onClose() },
                        contentAlignment = Alignment.Center
                    ) {
                        Text("$m 分钟", fontSize = 14.sp, color = PlayerInk)
                    }
                }
                if (row.size == 1) Spacer(Modifier.weight(1f))
            }
        }
        Row(
            Modifier
                .fillMaxWidth()
                .height(48.dp)
                .clip(RoundedCornerShape(14.dp))
                .background(Color(0xFF22273A))
                .clickable { onPickUnitEnd(); onClose() }
                .padding(horizontal = 14.dp),
            verticalAlignment = Alignment.CenterVertically
        ) {
            Text("本课播完就停", fontSize = 14.sp, color = PlayerInk)
        }
        if (active) {
            TextButton(
                onClick = { onClear(); onClose() },
                modifier = Modifier.fillMaxWidth().padding(top = 8.dp)
            ) {
                Text("关闭定时")
            }
        }
    }
}
