package com.lingua.app.ui.screens

import androidx.compose.animation.animateColorAsState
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
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.text.KeyboardActions
import androidx.compose.foundation.text.KeyboardOptions
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.filled.Add
import androidx.compose.material.icons.filled.Close
import androidx.compose.material.icons.filled.DateRange
import androidx.compose.material.icons.filled.KeyboardArrowDown
import androidx.compose.material.icons.filled.PlayArrow
import androidx.compose.material.icons.filled.Remove
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.Button
import androidx.compose.material3.FilledTonalIconButton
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
import androidx.compose.ui.focus.onFocusChanged
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.semantics.Role
import androidx.compose.ui.semantics.selected
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.text.TextRange
import androidx.compose.ui.text.TextStyle
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.input.ImeAction
import androidx.compose.ui.text.input.KeyboardType
import androidx.compose.ui.text.input.TextFieldValue
import androidx.compose.ui.text.style.TextAlign
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import com.lingua.app.data.course.CourseHolder
import com.lingua.app.data.store.AppGraph
import com.lingua.app.data.store.HistoryEntry
import com.lingua.app.data.store.Ref
import com.lingua.app.data.store.Settings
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

private val RANGES_BEFORE_CUSTOM = listOf("today", "yesterday")
private const val RANGE_ALL = "all"
internal val RECENT_CUSTOM_PRESETS = listOf(3, 7, 10, 30, 90)

internal fun recentRangeLabel(range: String): String {
    val normalized = Settings.normalizeRecentRange(range)
    return when (normalized) {
        "today" -> "今日"
        "yesterday" -> "昨日"
        "all" -> "全部"
        else -> "最近 $normalized 天"
    }
}

internal fun recentRangeDays(range: String): Int? =
    Settings.normalizeRecentRange(range).toIntOrNull()

/** 数字档含今天，按自然日算；null 表示不设起点。昨日单独按「仅昨天」过滤。 */
internal fun recentRangeCutoff(range: String, today: LocalDate = LocalDate.now()): LocalDate? {
    return when (val normalized = Settings.normalizeRecentRange(range)) {
        "yesterday" -> today.minusDays(1)
        "all" -> null
        "today" -> today
        else -> {
            val days = normalized.toIntOrNull() ?: 1
            today.minusDays((days - 1).toLong())
        }
    }
}

internal fun recentEntriesForRange(
    store: StoreState,
    range: String,
    today: LocalDate = LocalDate.now()
): List<HistoryEntry> {
    val normalized = Settings.normalizeRecentRange(range)
    val cutoff = recentRangeCutoff(normalized, today)
    val yesterday = today.minusDays(1)
    return store.history
        .filterNot { "${it.courseId}|${it.unitId}" in store.recentHidden }
        .filter { h ->
            val date = Instant.ofEpochMilli(h.at).atZone(ZoneId.systemDefault()).toLocalDate()
            when (normalized) {
                "all" -> true
                "yesterday" -> date == yesterday
                else -> cutoff != null && date >= cutoff
            }
        }
}

internal fun visibleRecentEntries(store: StoreState): List<HistoryEntry> =
    recentEntriesForRange(store, store.settings.recentRange)

internal fun visibleRecent(store: StoreState): List<Pair<String, String>> =
    visibleRecentEntries(store).map { it.courseId to it.unitId }

internal fun recentEmptyText(range: String): String {
    val normalized = Settings.normalizeRecentRange(range)
    return when (normalized) {
        "today" -> "今天没听过"
        "yesterday" -> "昨天没有播放记录"
        "all" -> "还没有播放记录"
        else -> "最近 $normalized 天没有播放记录"
    }
}

internal fun formatRecentDay(date: LocalDate, today: LocalDate): String =
    if (date.year == today.year) "${date.monthValue}月${date.dayOfMonth}日"
    else "${date.year}年${date.monthValue}月${date.dayOfMonth}日"

/** 最近 N 天的自然日窗口文案：单日显示今天，跨年时补年份。 */
internal fun recentWindowText(days: Int, today: LocalDate = LocalDate.now()): String {
    val d = Settings.normalizeRecentCustomDays(days)
    if (d == 1) return "今天 · ${formatRecentDay(today, today)}"
    val start = today.minusDays((d - 1).toLong())
    val startText = if (start.year != today.year) {
        "${start.year}年${start.monthValue}月${start.dayOfMonth}日"
    } else {
        "${start.monthValue}月${start.dayOfMonth}日"
    }
    val endText = if (start.year != today.year) {
        "${today.year}年${today.monthValue}月${today.dayOfMonth}日"
    } else {
        "${today.monthValue}月${today.dayOfMonth}日"
    }
    return "$startText – $endText · 含今天"
}

/**
 * 自定义天数输入框的纯逻辑：过滤非 ASCII 数字、校验 1..365、步进加减。
 * 抽出来便于单测覆盖边界（0 / 1 / 365 / 366 / 空串 / 粘贴超长）。
 */
internal object RecentDaysInput {
    const val MIN = Settings.RECENT_DAYS_MIN
    const val MAX = Settings.RECENT_DAYS_MAX
    private const val MAX_DIGITS = 4

    fun sanitize(raw: String): String =
        raw.filter { it in '0'..'9' }.take(MAX_DIGITS)

    fun parse(text: String): Int? {
        val n = text.toIntOrNull() ?: return null
        return if (n in MIN..MAX) n else null
    }

    fun error(text: String): String? {
        if (text.isEmpty()) return null
        val n = text.toIntOrNull() ?: return "请输入数字"
        return when {
            n < MIN -> "最少 $MIN 天"
            n > MAX -> "最多 $MAX 天"
            else -> null
        }
    }

    fun step(currentText: String, delta: Int, fallback: Int): String {
        val base = parse(currentText) ?: Settings.normalizeRecentCustomDays(fallback)
        return (base + delta).coerceIn(MIN, MAX).toString()
    }
}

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
    val today = LocalDate.now()
    val range = Settings.normalizeRecentRange(store.settings.recentRange)
    val customDays = recentRangeDays(range)
        ?: Settings.normalizeRecentCustomDays(store.settings.recentCustomDays)
    val recentEntries = recentEntriesForRange(store, range, today)
    val refs = when {
        isRecent -> recentEntries.map { Ref(it.unitId, -1, it.courseId) }
        isCourse -> pkg?.units?.map { Ref(it.id, -1, pkg.id) }.orEmpty()
        else -> playlist?.refs.orEmpty()
    }

    var undoHidden by remember { mutableStateOf<Set<String>?>(null) }
    var query by remember(playlistId) { mutableStateOf("") }
    var filter by remember(playlistId) { mutableStateOf("all") }
    var showRecentSheet by remember(playlistId) { mutableStateOf(false) }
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
                        RANGES_BEFORE_CUSTOM.forEach { key ->
                            RangeChip(
                                label = recentRangeLabel(key),
                                selected = range == key,
                                onClick = {
                                    AppGraph.store.setSettings(
                                        store.settings.copy(recentRange = key)
                                    )
                                }
                            )
                        }
                        RangeChip(
                            label = "最近 $customDays 天",
                            selected = recentRangeDays(range) != null,
                            showPickerHint = true,
                            onClick = { showRecentSheet = true }
                        )
                        RangeChip(
                            label = recentRangeLabel(RANGE_ALL),
                            selected = range == RANGE_ALL,
                            onClick = {
                                AppGraph.store.setSettings(
                                    store.settings.copy(recentRange = RANGE_ALL)
                                )
                            }
                        )
                    }
                    val activeDays = recentRangeDays(range)
                    if (activeDays != null) {
                        Spacer(Modifier.height(8.dp))
                        Row(verticalAlignment = Alignment.CenterVertically) {
                            Icon(
                                Icons.Default.DateRange,
                                null,
                                tint = InkMuted,
                                modifier = Modifier.size(13.dp)
                            )
                            Spacer(Modifier.width(5.dp))
                            Text(
                                recentWindowText(activeDays, today),
                                fontSize = 10.sp,
                                color = InkMuted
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
                            recentEmptyText(range),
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

    if (showRecentSheet) {
        RecentDaysDialog(
            initialDays = customDays,
            store = store,
            today = today,
            onDismiss = { showRecentSheet = false },
            onApply = { days ->
                AppGraph.store.setSettings(
                    AppGraph.store.state.value.settings.copy(
                        recentRange = days.toString(),
                        recentCustomDays = days
                    )
                )
                showRecentSheet = false
            }
        )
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
private fun RangeChip(
    label: String,
    selected: Boolean,
    showPickerHint: Boolean = false,
    onClick: () -> Unit
) {
    val bg by animateColorAsState(
        targetValue = if (selected) Brand else Color(0xFFF1F2F8),
        label = "rangeChipBg"
    )
    val fg by animateColorAsState(
        targetValue = if (selected) Color.White else InkMuted,
        label = "rangeChipFg"
    )
    Row(
        Modifier
            .clip(RoundedCornerShape(999.dp))
            .background(bg)
            .clickable(role = Role.Button, onClick = onClick)
            .semantics { this.selected = selected }
            .heightIn(min = 38.dp)
            .padding(horizontal = 13.dp, vertical = 8.dp),
        verticalAlignment = Alignment.CenterVertically,
        horizontalArrangement = Arrangement.spacedBy(2.dp)
    ) {
        Text(
            label,
            fontSize = 12.sp,
            fontWeight = if (selected) FontWeight.SemiBold else FontWeight.Normal,
            color = fg
        )
        if (showPickerHint) {
            Icon(
                Icons.Default.KeyboardArrowDown,
                contentDescription = "选择天数",
                tint = fg.copy(alpha = 0.85f),
                modifier = Modifier.size(15.dp)
            )
        }
    }
}

@OptIn(ExperimentalLayoutApi::class)
@Composable
private fun RecentDaysDialog(
    initialDays: Int,
    store: StoreState,
    today: LocalDate,
    onDismiss: () -> Unit,
    onApply: (Int) -> Unit
) {
    val startDays = Settings.normalizeRecentCustomDays(initialDays)
    val startText = startDays.toString()
    var field by remember {
        mutableStateOf(TextFieldValue(startText, TextRange(startText.length)))
    }
    var autoSelected by remember { mutableStateOf(false) }
    val text = field.text
    val days = RecentDaysInput.parse(text)
    val error = RecentDaysInput.error(text)
    val count = days?.let { recentEntriesForRange(store, it.toString(), today).size }

    AlertDialog(
        onDismissRequest = onDismiss,
        title = {
            Column {
                Text(
                    "最近 N 天",
                    fontSize = 18.sp,
                    fontWeight = FontWeight.Bold,
                    color = InkPrimary
                )
                Text(
                    "选择最近多少天听过的课程",
                    fontSize = 11.sp,
                    color = InkMuted,
                    modifier = Modifier.padding(top = 2.dp)
                )
            }
        },
        text = {
            Column(Modifier.fillMaxWidth()) {
                Text(
                    "只改变「最近播放」显示哪些课，不影响学习记录。",
                    fontSize = 11.sp,
                    lineHeight = 16.sp,
                    color = InkMuted
                )
                Spacer(Modifier.height(12.dp))
                FlowRow(
                    horizontalArrangement = Arrangement.spacedBy(6.dp),
                    verticalArrangement = Arrangement.spacedBy(6.dp)
                ) {
                    RECENT_CUSTOM_PRESETS.forEach { preset ->
                        RangeChip(
                            label = "$preset 天",
                            selected = days == preset,
                            onClick = {
                                val t = preset.toString()
                                field = TextFieldValue(t, TextRange(t.length))
                            }
                        )
                    }
                }
                Spacer(Modifier.height(14.dp))
                Row(
                    Modifier.fillMaxWidth(),
                    verticalAlignment = Alignment.CenterVertically,
                    horizontalArrangement = Arrangement.Center
                ) {
                    FilledTonalIconButton(
                        onClick = {
                            val t = RecentDaysInput.step(text, -1, startDays)
                            field = TextFieldValue(t, TextRange(t.length))
                        },
                        enabled = days != null && days > RecentDaysInput.MIN,
                        modifier = Modifier.size(44.dp)
                    ) {
                        Icon(Icons.Default.Remove, "减少一天", modifier = Modifier.size(20.dp))
                    }
                    Spacer(Modifier.width(10.dp))
                    OutlinedTextField(
                        value = field,
                        onValueChange = { raw ->
                            val clean = RecentDaysInput.sanitize(raw.text)
                            // 合法输入保留原光标/选区；过滤掉非法字符时把光标收到末尾
                            field = if (clean == raw.text) raw
                            else TextFieldValue(clean, TextRange(clean.length))
                        },
                        modifier = Modifier
                            .width(112.dp)
                            .onFocusChanged { state ->
                                if (state.isFocused && !autoSelected) {
                                    autoSelected = true
                                    field = field.copy(selection = TextRange(0, field.text.length))
                                }
                            },
                        singleLine = true,
                        textStyle = TextStyle(
                            fontSize = 20.sp,
                            fontWeight = FontWeight.Bold,
                            color = InkPrimary,
                            textAlign = TextAlign.Center
                        ),
                        isError = error != null,
                        suffix = { Text("天", fontSize = 12.sp, color = InkMuted) },
                        keyboardOptions = KeyboardOptions(
                            keyboardType = KeyboardType.Number,
                            imeAction = ImeAction.Done
                        ),
                        keyboardActions = KeyboardActions(
                            onDone = { days?.let(onApply) }
                        )
                    )
                    Spacer(Modifier.width(10.dp))
                    FilledTonalIconButton(
                        onClick = {
                            val t = RecentDaysInput.step(text, 1, startDays)
                            field = TextFieldValue(t, TextRange(t.length))
                        },
                        enabled = days != null && days < RecentDaysInput.MAX,
                        modifier = Modifier.size(44.dp)
                    ) {
                        Icon(Icons.Default.Add, "增加一天", modifier = Modifier.size(20.dp))
                    }
                }
                Row(
                    Modifier.fillMaxWidth().padding(top = 4.dp),
                    horizontalArrangement = Arrangement.Center
                ) {
                    Text(
                        error ?: "可输入 ${RecentDaysInput.MIN}–${RecentDaysInput.MAX} 天",
                        fontSize = 10.sp,
                        color = if (error != null) Color(0xFFC0392B) else InkMuted
                    )
                }
                Spacer(Modifier.height(10.dp))
                Column(
                    Modifier
                        .fillMaxWidth()
                        .clip(RoundedCornerShape(14.dp))
                        .background(Color(0xFFF6F7FB))
                        .padding(horizontal = 12.dp, vertical = 10.dp)
                ) {
                    Row(verticalAlignment = Alignment.CenterVertically) {
                        Icon(
                            Icons.Default.DateRange,
                            null,
                            tint = if (days != null) Brand else InkMuted,
                            modifier = Modifier.size(15.dp)
                        )
                        Spacer(Modifier.width(6.dp))
                        Text(
                            if (days != null) recentWindowText(days, today) else "输入天数后预览范围",
                            fontSize = 12.sp,
                            fontWeight = FontWeight.SemiBold,
                            color = if (days != null) InkPrimary else InkMuted
                        )
                    }
                    Spacer(Modifier.height(4.dp))
                    Text(
                        when {
                            days == null -> "范围需在 ${RecentDaysInput.MIN}–${RecentDaysInput.MAX} 天之间"
                            count == 0 -> "这个范围内还没有播放记录"
                            else -> "这个范围内有 $count 条播放记录"
                        },
                        fontSize = 11.sp,
                        color = if (count != null && count > 0) Brand else InkMuted
                    )
                }
            }
        },
        confirmButton = {
            TextButton(
                onClick = { days?.let(onApply) },
                enabled = days != null
            ) {
                Text("应用", fontWeight = FontWeight.SemiBold)
            }
        },
        dismissButton = {
            TextButton(onClick = onDismiss) { Text("取消") }
        }
    )
}
