package com.lingua.app.ui.screens

import androidx.compose.foundation.ExperimentalFoundationApi
import androidx.compose.foundation.background
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.PaddingValues
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.LazyRow
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.lazy.rememberLazyListState
import androidx.compose.foundation.pager.HorizontalPager
import androidx.compose.foundation.pager.rememberPagerState
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.filled.Add
import androidx.compose.material.icons.filled.Close
import androidx.compose.material.icons.filled.Favorite
import androidx.compose.material.icons.filled.FavoriteBorder
import androidx.compose.material.icons.filled.OpenInFull
import androidx.compose.material.icons.filled.Pause
import androidx.compose.material.icons.filled.PlayArrow
import androidx.compose.material.icons.filled.Search
import androidx.compose.material.icons.filled.Storage
import androidx.compose.material.icons.filled.Sync
import androidx.compose.material3.Button
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.collectAsState
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.runtime.snapshotFlow
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextAlign
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import com.lingua.app.data.course.CourseHolder
import com.lingua.app.data.course.CoursePackage
import com.lingua.app.data.course.CourseUnit
import com.lingua.app.data.course.UnitGroup
import com.lingua.app.data.store.AppGraph
import com.lingua.app.data.store.Ref
import com.lingua.app.data.store.StoreState
import com.lingua.app.data.store.completedCount
import com.lingua.app.data.store.isCompleted
import com.lingua.app.player.PlaybackBus
import com.lingua.app.player.PlayerApi
import com.lingua.app.ui.ImportIntent
import com.lingua.app.ui.NavState
import com.lingua.app.ui.PageHeader
import com.lingua.app.ui.Screen
import com.lingua.app.ui.SectionLabel
import com.lingua.app.ui.SmallPill
import com.lingua.app.ui.SoftCard
import com.lingua.app.ui.theme.Brand
import com.lingua.app.ui.theme.InkMuted
import com.lingua.app.ui.theme.InkPrimary
import kotlinx.coroutines.flow.distinctUntilChanged
import kotlinx.coroutines.flow.map

@OptIn(ExperimentalFoundationApi::class)
@Composable
fun LibraryScreen(nav: NavState, store: StoreState) {
    var query by remember { mutableStateOf("") }
    var filter by remember { mutableStateOf("all") }
    var seriesFilter by remember { mutableStateOf("") }
    val listRev by AppGraph.registry.listRevision.collectAsState()
    val entries = remember(listRev) { AppGraph.registry.all() }
    val seriesGroups = remember(entries) {
        entries.groupBy { it.seriesId.ifBlank { it.id } }
    }
    val showSeriesFilter = seriesGroups.values.any { it.size > 1 }
    val visibleEntries = entries.filter {
        seriesFilter.isBlank() || it.seriesId.ifBlank { it.id } == seriesFilter
    }
    val updateCount = entries.count { it.hasUpdate }
    // activeCourseId 现在只是「上次翻到哪本」，与正在播放的课程无关：
    // 可以一边放着 NCE，一边翻 Coffee Break 的课表。
    val browsingId = store.settings.activeCourseId
    val course = remember(browsingId, listRev) {
        AppGraph.registry.get(browsingId) ?: CourseHolder.course
    }
    // 只订阅「哪门课的哪一课 + 是否在播」，避免播放进度每 200ms 触发整表重组。
    // 必须带 courseId：换教材后 unitId 可能和正在播的那门课重名。
    val playing by remember {
        PlaybackBus.state
            .map { Triple(it.courseId, it.unitId, it.isPlaying) }
            .distinctUntilChanged()
    }.collectAsState(Triple("", "", false))

    // 左右滑动切换课程包：列表本身就是一页一本教材。
    val chipListState = rememberLazyListState()
    val pagerState = rememberPagerState(
        initialPage = visibleEntries.indexOfFirst { it.id == browsingId }.coerceAtLeast(0),
        pageCount = { visibleEntries.size.coerceAtLeast(1) }
    )
    LaunchedEffect(visibleEntries, browsingId) {
        val target = visibleEntries.indexOfFirst { it.id == browsingId }
        if (target >= 0 && !pagerState.isScrollInProgress && pagerState.currentPage != target) {
            pagerState.animateScrollToPage(target)
        }
        if (target >= 0) chipListState.animateScrollToItem(target)
    }
    LaunchedEffect(pagerState, visibleEntries) {
        snapshotFlow { pagerState.settledPage }.collect { page ->
            visibleEntries.getOrNull(page)?.let { entry ->
                if (entry.id != browsingId) AppGraph.store.setActiveCourse(entry.id)
            }
        }
    }

    Column(Modifier.fillMaxSize()) {
        PageHeader(
            title = "教材库",
            subtitle = (if (course.seriesTitle.isNotBlank() && course.seriesTitle != course.title)
                "${course.seriesTitle} · " else "") +
                "${course.title} · ${course.units.size} 课" +
                (if (course.unitsWithSubtitles() > 0) " · 逐句 ${course.unitsWithSubtitles()}" else " · 仅整课") +
                (if (updateCount > 0) " · $updateCount 个有更新" else ""),
            actions = {
                IconButton(onClick = { nav.goImport(ImportIntent.Add) }) {
                    Icon(Icons.Default.Add, "导入本地课程", tint = Brand)
                }
                IconButton(onClick = { nav.goImport(ImportIntent.Update) }) {
                    Icon(
                        Icons.Default.Sync,
                        "检查更新",
                        tint = if (updateCount > 0) Brand else InkMuted
                    )
                }
                IconButton(onClick = { nav.go(Screen.Cache) }) {
                    Icon(Icons.Default.Storage, "缓存管理", tint = InkMuted)
                }
            }
        )

        // 同一系列的多个课程包先按系列收拢；只有一个系列时保持原来的横向 chips
        if (showSeriesFilter) {
            LazyRow(
                contentPadding = PaddingValues(horizontal = 20.dp),
                horizontalArrangement = Arrangement.spacedBy(8.dp)
            ) {
                item {
                    Text(
                        "全部系列",
                        fontSize = 11.sp,
                        color = if (seriesFilter.isBlank()) Color.White else InkMuted,
                        modifier = Modifier
                            .clip(RoundedCornerShape(999.dp))
                            .background(if (seriesFilter.isBlank()) Brand else Color.White)
                            .clickable { seriesFilter = "" }
                            .padding(horizontal = 12.dp, vertical = 6.dp)
                    )
                }
                items(seriesGroups.entries.toList(), key = { it.key }) { (sid, group) ->
                    Text(
                        group.first().seriesTitle.ifBlank { sid },
                        fontSize = 11.sp,
                        color = if (seriesFilter == sid) Color.White else InkMuted,
                        modifier = Modifier
                            .clip(RoundedCornerShape(999.dp))
                            .background(if (seriesFilter == sid) Brand else Color.White)
                            .clickable {
                                seriesFilter = sid
                                if (entries.none {
                                        it.id == browsingId &&
                                            it.seriesId.ifBlank { it.id } == sid
                                    }) {
                                    AppGraph.store.setActiveCourse(group.first().id)
                                }
                            }
                            .padding(horizontal = 12.dp, vertical = 6.dp)
                    )
                }
            }
        }

        // 多课程切换
        LazyRow(
            state = chipListState,
            contentPadding = PaddingValues(horizontal = 20.dp),
            horizontalArrangement = Arrangement.spacedBy(8.dp)
        ) {
            items(visibleEntries, key = { it.id }) { entry ->
                val active = entry.id == browsingId
                Text(
                    entry.title + if (entry.hasUpdate) " · 更新" else "",
                    fontSize = 12.sp,
                    fontWeight = if (active) FontWeight.SemiBold else FontWeight.Normal,
                    color = if (active) Color.White else InkPrimary,
                    maxLines = 1,
                    modifier = Modifier
                        .clip(RoundedCornerShape(999.dp))
                        .background(if (active) Brand else Color.White)
                        .clickable {
                            // 只记「上次翻到哪本」，不影响正在播放的内容
                            if (!active) AppGraph.store.setActiveCourse(entry.id)
                        }
                        .padding(horizontal = 14.dp, vertical = 8.dp)
                )
            }
            item {
                Text(
                    "＋ 导入",
                    fontSize = 12.sp,
                    color = InkMuted,
                    modifier = Modifier
                        .clip(RoundedCornerShape(999.dp))
                        .background(Color.White)
                        .clickable { nav.goImport(ImportIntent.Add) }
                        .padding(horizontal = 14.dp, vertical = 8.dp)
                )
            }
        }

        Spacer(Modifier.height(12.dp))

        OutlinedTextField(
            value = query,
            onValueChange = { query = it },
            singleLine = true,
            placeholder = { Text("搜课程 / 课号", fontSize = 13.sp) },
            leadingIcon = { Icon(Icons.Default.Search, null, tint = InkMuted, modifier = Modifier.size(18.dp)) },
            trailingIcon = {
                if (query.isNotEmpty()) {
                    IconButton(onClick = { query = "" }) {
                        Icon(Icons.Default.Close, "清空搜索", tint = InkMuted, modifier = Modifier.size(18.dp))
                    }
                }
            },
            shape = RoundedCornerShape(16.dp),
            modifier = Modifier.padding(horizontal = 20.dp).fillMaxWidth()
        )

        Spacer(Modifier.height(10.dp))
        // 课程多时筛选文案会变长，横向可滚，避免被裁掉
        LazyRow(
            contentPadding = PaddingValues(horizontal = 20.dp),
            horizontalArrangement = Arrangement.spacedBy(8.dp)
        ) {
            items(
                listOf(
                    "all" to "全部 ${course.units.size}",
                    "done" to "已学 ${store.completedCount(course.id)}",
                    "fav" to "收藏",
                    "cached" to "离线 ${AppGraph.cache.cachedCount(course.id)}"
                ),
                key = { it.first }
            ) { (key, label) ->
                Box(Modifier.clickable { filter = key }) { SmallPill(label, active = filter == key) }
            }
        }

        Spacer(Modifier.height(8.dp))

        if (visibleEntries.isEmpty()) {
            Column(
                Modifier.weight(1f).fillMaxWidth().padding(horizontal = 40.dp),
                horizontalAlignment = Alignment.CenterHorizontally,
                verticalArrangement = Arrangement.Center
            ) {
                Icon(
                    Icons.Default.Storage,
                    null,
                    tint = Color(0xFFC7CBD8),
                    modifier = Modifier.size(40.dp)
                )
                Spacer(Modifier.height(12.dp))
                Text(
                    "还没有课程包",
                    fontSize = 14.sp,
                    fontWeight = FontWeight.Medium,
                    color = InkPrimary
                )
                Spacer(Modifier.height(14.dp))
                Button(
                    onClick = { nav.goImport(ImportIntent.Add) },
                    shape = RoundedCornerShape(999.dp)
                ) {
                    Text("导入课程包", fontSize = 13.sp)
                }
            }
        } else {
            if (visibleEntries.size > 1) {
                Row(
                    Modifier
                        .fillMaxWidth()
                        .padding(horizontal = 20.dp, vertical = 2.dp),
                    horizontalArrangement = Arrangement.SpaceBetween
                ) {
                    Text("← 左右滑动切换课程 →", fontSize = 10.sp, color = InkMuted)
                    Text(
                        "${pagerState.currentPage + 1} / ${visibleEntries.size}",
                        fontSize = 10.sp,
                        color = InkMuted
                    )
                }
            }
            HorizontalPager(
                state = pagerState,
                modifier = Modifier.weight(1f).fillMaxWidth(),
                key = { page -> visibleEntries.getOrNull(page)?.id ?: page }
            ) { page ->
                val entry = visibleEntries.getOrNull(page) ?: return@HorizontalPager
                val pageCourse = remember(entry.id, listRev) {
                    AppGraph.registry.get(entry.id) ?: course
                }
                CourseUnitsPage(
                    course = pageCourse,
                    query = query,
                    filter = filter,
                    store = store,
                    nav = nav,
                    playing = playing,
                    onClearFilters = { query = ""; filter = "all" },
                    onImport = { nav.goImport(ImportIntent.Add) }
                )
            }
        }
    }
}

@Composable
private fun CourseUnitsPage(
    course: CoursePackage,
    query: String,
    filter: String,
    store: StoreState,
    nav: NavState,
    playing: Triple<String, String, Boolean>,
    onClearFilters: () -> Unit,
    onImport: () -> Unit
) {
    val visible = course.units.filter { u ->
        val matches = query.isBlank() || u.title.contains(query, true) ||
            u.lessonLabel.contains(query, true) || u.id.contains(query, true)
        val byFilter = when (filter) {
            "done" -> store.isCompleted(course.id, u.id)
            "fav" -> store.favorites.any { it.courseId == course.id && it.unitId == u.id }
            "cached" -> AppGraph.cache.isUnitCached(course.id, u)
            else -> true
        }
        matches && byFilter
    }
    if (visible.isEmpty()) {
        val emptyCourse = course.units.isEmpty()
        Column(
            Modifier.fillMaxSize().padding(horizontal = 40.dp),
            horizontalAlignment = Alignment.CenterHorizontally,
            verticalArrangement = Arrangement.Center
        ) {
            Icon(
                if (emptyCourse) Icons.Default.Storage else Icons.Default.Search,
                null,
                tint = Color(0xFFC7CBD8),
                modifier = Modifier.size(40.dp)
            )
            Spacer(Modifier.height(12.dp))
            Text(
                if (emptyCourse) "这个课程包没有单元" else "没有匹配的课程",
                fontSize = 14.sp,
                fontWeight = FontWeight.Medium,
                color = InkPrimary
            )
            if (!emptyCourse) {
                Spacer(Modifier.height(4.dp))
                Text(
                    "换个关键词，或切回「全部」",
                    fontSize = 12.sp,
                    color = InkMuted,
                    textAlign = TextAlign.Center
                )
            }
            Spacer(Modifier.height(14.dp))
            if (emptyCourse) {
                Button(onClick = onImport, shape = RoundedCornerShape(999.dp)) {
                    Text("导入课程包", fontSize = 13.sp)
                }
            } else {
                TextButton(onClick = onClearFilters) {
                    Text("清空搜索与筛选", fontSize = 13.sp)
                }
            }
        }
    } else {
        LazyColumn(Modifier.fillMaxSize()) {
            val groups = course.groups.ifEmpty {
                listOf(UnitGroup("all", "全部课程", 1, course.units.size))
            }
            groups.forEach { group ->
                val rows = visible.filter { it.index in group.from..group.to }
                if (rows.isNotEmpty()) {
                    item(key = "header-${group.id}") {
                        SectionLabel(group.title, "${rows.size} 课")
                    }
                    items(rows, key = { it.id }) { u ->
                        UnitRow(
                            u,
                            course.id,
                            store,
                            nav,
                            isCurrent = playing.first == course.id && playing.second == u.id,
                            isPlaying = playing.first == course.id &&
                                playing.second == u.id && playing.third
                        )
                    }
                }
            }
            item { Spacer(Modifier.height(16.dp)) }
        }
    }
}

@Composable
private fun UnitRow(
    u: CourseUnit,
    courseId: String,
    store: StoreState,
    nav: NavState,
    isCurrent: Boolean,
    isPlaying: Boolean
) {
    val cached = AppGraph.cache.isUnitCached(courseId, u)
    val favRef = remember(courseId, u.id) { Ref(u.id, -1, courseId) }
    val fav = store.favorites.contains(favRef)
    val done = store.isCompleted(courseId, u.id)

    SoftCard(
        Modifier.padding(horizontal = 20.dp, vertical = 5.dp),
        onClick = {
            // 与右侧展开图标统一：点了就进播放页。
            // 已经在这课时只切播放/暂停，避免误触把进度打回第 1 句。
            val st = PlaybackBus.state.value
            if (!st.isUnit(courseId, u.id)) {
                PlayerApi.act { it.playFrom(courseId, u.id, 0) }
            }
            nav.openPlayer()
        }
    ) {
        Row(verticalAlignment = Alignment.CenterVertically) {
            if (isCurrent) {
                // 正在播/暂停的这一课用图标替掉课号，列表里一眼能看出来
                Box(Modifier.width(34.dp)) {
                    Icon(
                        if (isPlaying) Icons.Default.Pause else Icons.Default.PlayArrow,
                        if (isPlaying) "正在播放" else "已暂停",
                        tint = Brand,
                        modifier = Modifier.size(18.dp)
                    )
                }
            } else {
                Text(
                    "%02d".format(u.index),
                    fontSize = 16.sp,
                    fontWeight = FontWeight.Bold,
                    color = if (done) Brand else InkMuted,
                    modifier = Modifier.width(34.dp)
                )
            }
            Column(Modifier.weight(1f)) {
                Text(u.title, fontSize = 15.sp, fontWeight = FontWeight.SemiBold, color = InkPrimary)
                val hasVideo = u.mediaKind == "video" || u.audio.any { it.isVideo() }
                val hasAudio = u.mediaKind == "audio" || u.audio.any { !it.isVideo() }
                val media = when {
                    hasVideo && hasAudio -> "音视频"
                    hasVideo -> "视频"
                    else -> ""
                }
                Text(
                    listOfNotNull(
                        u.lessonLabel.ifBlank { null },
                        media.ifBlank { null },
                        if (u.audio.any { it.lrc.isNotBlank() }) "逐句" else "仅整课"
                    ).joinToString(" · "),
                    fontSize = 11.sp,
                    color = InkMuted,
                    modifier = Modifier.padding(top = 3.dp)
                )
            }
            if (cached) {
                Box(Modifier.padding(end = 4.dp)) { SmallPill("离线", active = true) }
            }
            IconButton(onClick = {
                // 正在播这一课时直接过去，不重新从头起播；同样要按课程 + 单元判断
                if (!PlaybackBus.state.value.isUnit(courseId, u.id)) {
                    PlayerApi.act { it.playFrom(courseId, u.id, 0) }
                }
                nav.openPlayer()
            }) {
                Icon(
                    Icons.Default.OpenInFull,
                    "展开播放页",
                    tint = Brand,
                    modifier = Modifier.size(18.dp)
                )
            }
            IconButton(onClick = { AppGraph.store.toggleFavorite(favRef) }) {
                Icon(
                    if (fav) Icons.Default.Favorite else Icons.Default.FavoriteBorder,
                    "收藏整课",
                    tint = if (fav) Brand else InkMuted,
                    modifier = Modifier.size(20.dp)
                )
            }
        }
    }
}
