package com.lingua.app.ui.screens

import androidx.compose.foundation.background
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.ExperimentalLayoutApi
import androidx.compose.foundation.layout.FlowRow
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.filled.Close
import androidx.compose.material.icons.filled.PlayArrow
import androidx.compose.material3.Button
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import com.lingua.app.data.course.CourseHolder
import com.lingua.app.data.store.AppGraph
import com.lingua.app.data.store.HistoryEntry
import com.lingua.app.data.store.Ref
import com.lingua.app.data.store.StoreState
import com.lingua.app.player.PlayState
import com.lingua.app.player.PlayerApi
import com.lingua.app.ui.NavState
import com.lingua.app.ui.PageHeader
import com.lingua.app.ui.SoftCard
import com.lingua.app.ui.theme.Brand
import com.lingua.app.ui.theme.InkMuted
import com.lingua.app.ui.theme.InkPrimary
import kotlinx.coroutines.delay
import java.time.Instant
import java.time.LocalDate
import java.time.ZoneId
import java.time.format.DateTimeFormatter

private val RANGES = listOf("today", "yesterday", "3", "7", "10", "30", "all")

internal fun recentRangeLabel(range: String): String = when (range) {
    "today" -> "今日"
    "yesterday" -> "昨日"
    "all" -> "全部"
    else -> "最近 $range 天"
}

/** 数字档含今天，按自然日算；null 表示不设起点。昨日单独按「仅昨天」过滤。 */
internal fun recentRangeCutoff(range: String, today: LocalDate = LocalDate.now()): LocalDate? = when (range) {
    "today" -> today
    "yesterday" -> today.minusDays(1)
    "3" -> today.minusDays(2)
    "7" -> today.minusDays(6)
    "10" -> today.minusDays(9)
    "30" -> today.minusDays(29)
    else -> null
}

internal fun visibleRecentEntries(store: StoreState): List<HistoryEntry> {
    val range = store.settings.recentRange
    val today = LocalDate.now()
    val cutoff = recentRangeCutoff(range, today)
    val yesterday = today.minusDays(1)
    return store.history
        .filterNot { "${it.courseId}|${it.unitId}" in store.recentHidden }
        .filter { h ->
            val date = Instant.ofEpochMilli(h.at).atZone(ZoneId.systemDefault()).toLocalDate()
            if (cutoff == null) true
            else if (range == "yesterday") date == yesterday
            else date >= cutoff
        }
}

internal fun visibleRecent(store: StoreState): List<Pair<String, String>> =
    visibleRecentEntries(store).map { it.courseId to it.unitId }

internal fun formatRecentTime(at: Long, now: LocalDate = LocalDate.now()): String {
    if (at <= 0L) return ""
    val dt = Instant.ofEpochMilli(at).atZone(ZoneId.systemDefault()).toLocalDateTime()
    val clock = dt.toLocalTime().format(DateTimeFormatter.ofPattern("HH:mm"))
    val date = dt.toLocalDate()
    return when (date) {
        now -> "今天 $clock"
        now.minusDays(1) -> "昨天 $clock"
        else -> {
            if (date.year == now.year) "${date.monthValue}月${date.dayOfMonth}日 $clock"
            else "${date.year}/${date.monthValue}/${date.dayOfMonth} $clock"
        }
    }
}

@OptIn(ExperimentalLayoutApi::class)
@Composable
fun PlaylistDetailScreen(nav: NavState, store: StoreState, play: PlayState, playlistId: String) {
    val scope = if (playlistId == "recent") "learn" else "pl:$playlistId"
    val isPlayingHere = play.playScope == scope
    val courseId = playlistId.removePrefix("course-")
    val isCourse = playlistId.startsWith("course-")
    val isRecent = playlistId == "recent"
    val playlist = store.playlists.firstOrNull { it.id == playlistId }
    val pkg = if (isCourse) AppGraph.registry.get(courseId) else null
    val title = when {
        isRecent -> "最近播放"
        isCourse -> pkg?.title ?: "教材"
        else -> playlist?.name ?: "播单"
    }
    val recentEntries = visibleRecentEntries(store)
    val refs = when {
        isRecent -> recentEntries.map { Ref(it.unitId, -1, it.courseId) }
        isCourse -> pkg?.units?.map { Ref(it.id, -1, pkg.id) }.orEmpty()
        else -> playlist?.refs.orEmpty()
    }

    var undoHidden by remember { mutableStateOf<Set<String>?>(null) }
    var query by remember(playlistId) { mutableStateOf("") }
    var filter by remember(playlistId) { mutableStateOf("all") }
    LaunchedEffect(undoHidden) {
        val snapshot = undoHidden ?: return@LaunchedEffect
        delay(5_000)
        if (undoHidden == snapshot) undoHidden = null
    }

    Column(Modifier.fillMaxSize()) {
        PageHeader(
            title = title,
            subtitle = "${refs.size} 条",
            onBack = { nav.back() },
            actions = {
                if (isPlayingHere) {
                    Text("正在播", fontSize = 11.sp, color = Brand, fontWeight = FontWeight.SemiBold)
                }
            }
        )
        Spacer(Modifier.height(4.dp))
        Button(
            onClick = {
                if (refs.isNotEmpty()) {
                    PlayerApi.act {
                        it.setQueue(refs, 0, title, scope)
                        nav.openPlayer()
                    }
                }
            },
            modifier = Modifier.padding(horizontal = 20.dp)
        ) {
            Icon(Icons.Default.PlayArrow, null, modifier = Modifier.size(16.dp))
            Text(" 播放全部", fontSize = 12.sp)
        }
        Spacer(Modifier.height(8.dp))

        if (undoHidden != null) {
            TextButton(onClick = {
                undoHidden?.let { AppGraph.store.restoreRecentHidden(it) }
                undoHidden = null
            }) { Text("撤销", color = Brand) }
        }

        LazyColumn(Modifier.fillMaxSize().padding(horizontal = 20.dp)) {
            if (isRecent) {
                item {
                    FlowRow(
                        horizontalArrangement = Arrangement.spacedBy(6.dp),
                        verticalArrangement = Arrangement.spacedBy(6.dp)
                    ) {
                        RANGES.forEach { key ->
                            RangeChip(
                                label = recentRangeLabel(key),
                                selected = store.settings.recentRange == key,
                                onClick = {
                                    AppGraph.store.setSettings(
                                        store.settings.copy(recentRange = key)
                                    )
                                }
                            )
                        }
                    }
                    Spacer(Modifier.height(10.dp))
                }
                items(recentEntries, key = { "${it.courseId}|${it.unitId}" }) { entry ->
                    val (_, unitTitle) = AppGraph.registry.describe(entry.courseId, entry.unitId)
                    Row(
                        Modifier
                            .fillMaxWidth()
                            .clickable {
                                PlayerApi.act { it.playFrom(entry.courseId, entry.unitId, 0) }
                            }
                            .padding(vertical = 8.dp),
                        verticalAlignment = Alignment.CenterVertically
                    ) {
                        Column(Modifier.weight(1f)) {
                            Text(unitTitle, fontSize = 13.sp, color = InkPrimary)
                            Text(formatRecentTime(entry.at), fontSize = 10.sp, color = InkMuted)
                        }
                        IconButton(onClick = {
                            undoHidden = store.recentHidden
                            AppGraph.store.hideFromRecent("${entry.courseId}|${entry.unitId}")
                        }) { Icon(Icons.Default.Close, "从最近播放隐藏", tint = InkMuted, modifier = Modifier.size(18.dp)) }
                    }
                }
                if (recentEntries.isEmpty()) {
                    item {
                        Text(
                            when (store.settings.recentRange) {
                                "today" -> "今天没听过"
                                "yesterday" -> "昨天没有播放记录"
                                else -> "这个范围内还没有播放记录"
                            },
                            fontSize = 12.sp,
                            color = InkMuted,
                            modifier = Modifier.padding(vertical = 24.dp)
                        )
                    }
                }
                item {
                    TextButton(onClick = {
                        undoHidden = store.recentHidden
                        AppGraph.store.clearRecent()
                    }) { Text("清空最近播放", color = Color(0xFFC0392B)) }
                }
            } else if (isCourse && pkg != null) {
                item {
                    OutlinedTextField(
                        value = query,
                        onValueChange = { query = it },
                        singleLine = true,
                        placeholder = { Text("搜索这一课的单元") },
                        modifier = Modifier.fillMaxWidth()
                    )
                    Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                        listOf("all" to "全部", "unheard" to "没听过", "heard" to "听过").forEach { (k, label) ->
                            TextButton(onClick = { filter = k }) { Text(label) }
                        }
                    }
                }
                items(
                    pkg.units.filter { u ->
                        u.title.contains(query, ignoreCase = true) &&
                            when (filter) {
                                "unheard" -> playlistSeg(store, scope, pkg.id, u.id) == 0
                                "heard" -> playlistSeg(store, scope, pkg.id, u.id) > 0
                                else -> true
                            }
                    },
                    key = { it.id }
                ) { u ->
                    val plSeg = playlistSeg(store, scope, pkg.id, u.id)
                    SoftCard(Modifier.padding(vertical = 4.dp), onClick = {
                        PlayerApi.act {
                            it.setQueue(listOf(Ref(u.id, -1, pkg.id)), 0, title, scope)
                            nav.openPlayer()
                        }
                    }) {
                        Text(u.title, fontSize = 14.sp, fontWeight = FontWeight.SemiBold)
                        if (plSeg > 0) {
                            Text("第 ${plSeg + 1} 句", fontSize = 11.sp, color = InkMuted)
                        }
                    }
                }
            } else if (playlist != null) {
                items(playlist.refs, key = { "${it.courseId}|${it.unitId}|${it.seg}" }) { r ->
                    val (courseTitle, unitTitle) = AppGraph.registry.describe(r.courseId, r.unitId)
                    val seg = playlistSeg(store, playlistId, r.courseId, r.unitId)
                    Row(Modifier.fillMaxWidth().padding(vertical = 8.dp), verticalAlignment = Alignment.CenterVertically) {
                        Column(Modifier.weight(1f)) {
                            Text(unitTitle, fontSize = 13.sp)
                            Text(
                                if (seg > 0) "$courseTitle · 第 ${seg + 1} 句" else courseTitle,
                                fontSize = 10.sp,
                                color = InkMuted
                            )
                        }
                        IconButton(onClick = { AppGraph.store.removeFromPlaylist(playlistId, r) }) {
                            Icon(Icons.Default.Close, "移出播单", tint = InkMuted, modifier = Modifier.size(18.dp))
                        }
                    }
                }
            }
        }
    }
}

/** StoreState 的同名字段会挡住成员函数调用，这里统一走这个纯读取辅助。 */
internal fun playlistSeg(
    store: StoreState,
    scope: String,
    courseId: String,
    unitId: String
): Int = store.playlistProgress[scope]?.get("$courseId|$unitId") ?: 0

@Composable
private fun RangeChip(label: String, selected: Boolean, onClick: () -> Unit) {
    Text(
        label,
        fontSize = 11.sp,
        color = if (selected) Color.White else InkMuted,
        modifier = Modifier
            .clip(RoundedCornerShape(999.dp))
            .background(if (selected) Brand else Color(0xFFF1F2F8))
            .clickable(onClick = onClick)
            .padding(horizontal = 10.dp, vertical = 6.dp)
    )
}
