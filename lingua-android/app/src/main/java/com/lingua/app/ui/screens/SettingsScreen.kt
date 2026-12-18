package com.lingua.app.ui.screens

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
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.verticalScroll
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.filled.Delete
import androidx.compose.material.icons.filled.Download
import androidx.compose.material.icons.filled.Settings
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.Slider
import androidx.compose.material3.Switch
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.collectAsState
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableIntStateOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import com.lingua.app.data.course.CourseHolder
import com.lingua.app.data.net.AppUpdater
import com.lingua.app.data.net.LanNet
import com.lingua.app.data.net.ProgressSync
import com.lingua.app.data.net.RemoteLog
import com.lingua.app.data.store.AppGraph
import com.lingua.app.data.store.Settings
import com.lingua.app.data.store.StoreState
import com.lingua.app.data.store.SubtitleOffset
import com.lingua.app.data.store.mergedDaily
import com.lingua.app.player.PlaybackBus
import com.lingua.app.player.PlayerApi
import com.lingua.app.ui.NavState
import com.lingua.app.ui.PageHeader
import com.lingua.app.ui.Screen
import com.lingua.app.ui.SectionLabel
import com.lingua.app.ui.SmallPill
import com.lingua.app.ui.SoftCard
import com.lingua.app.ui.components.fmtSpeed
import com.lingua.app.ui.theme.Brand
import com.lingua.app.ui.theme.InkMuted
import com.lingua.app.ui.theme.InkPrimary
import kotlinx.coroutines.launch

@Composable
fun SettingsScreen(nav: NavState, store: StoreState) {
    fun update(fn: (Settings) -> Settings) {
        AppGraph.store.setSettings(fn(AppGraph.store.state.value.settings))
        PlayerApi.act { it.refreshPrivacy() }
    }

    val ctx = LocalContext.current
    val scope = rememberCoroutineScope()
    var netBusy by remember { mutableStateOf(false) }
    var netMsg by remember { mutableStateOf<String?>(null) }
    val syncStatus by ProgressSync.status.collectAsState()

    Column(
        Modifier
            .fillMaxSize()
            .verticalScroll(rememberScrollState())
            .padding(bottom = 24.dp)
    ) {
        PageHeader(
            title = "设置",
            subtitle = "播放行为与隐私",
            onBack = { nav.back() }
        )

        SoftCard(Modifier.padding(horizontal = 20.dp, vertical = 5.dp)) {
            Text(
                "锁屏 / 耳机媒体键",
                fontSize = 15.sp,
                fontWeight = FontWeight.SemiBold,
                modifier = Modifier.padding(bottom = 12.dp)
            )
            OptionRow(
                listOf("sentence" to "上一句 / 下一句", "lesson" to "上一课 / 下一课"),
                store.settings.skipMode
            ) { update { it.copy(skipMode = this) } }
        }

        SoftCard(Modifier.padding(horizontal = 20.dp, vertical = 5.dp)) {
            Text(
                "锁屏 / 通知显示",
                fontSize = 15.sp,
                fontWeight = FontWeight.SemiBold,
                modifier = Modifier.padding(bottom = 12.dp)
            )
            OptionRow(
                listOf("full" to "课程名 + 当前句", "title" to "仅课程名", "hidden" to "完全隐身"),
                store.settings.displayMode
            ) { update { it.copy(displayMode = this) } }
        }

        SoftCard(Modifier.padding(horizontal = 20.dp, vertical = 5.dp)) {
            SwitchRow(
                "车机交换歌名 / 歌词",
                null,
                store.settings.btSwap
            ) { update { it.copy(btSwap = this) } }
        }

        SoftCard(Modifier.padding(horizontal = 20.dp, vertical = 5.dp)) {
            SwitchRow(
                "蓝牙断开即暂停",
                null,
                store.settings.btPause
            ) { update { it.copy(btPause = this) } }
            Spacer(Modifier.height(12.dp))
            SwitchRow(
                "逐句暂停",
                null,
                store.settings.sentenceMode
            ) { PlayerApi.act { it.setSentenceMode(!store.settings.sentenceMode) } }
            Spacer(Modifier.height(12.dp))
            SwitchRow(
                "屏幕隐私保护",
                null,
                store.settings.secureScreen
            ) { update { it.copy(secureScreen = this) } }
        }

        SoftCard(Modifier.padding(horizontal = 20.dp, vertical = 5.dp)) {
            Text(
                "播放倍速",
                fontSize = 15.sp,
                fontWeight = FontWeight.SemiBold,
                modifier = Modifier.padding(bottom = 10.dp)
            )
            val speeds = listOf(0.5f, 0.75f, 1.0f, 1.25f, 1.5f, 1.75f, 2.0f, 2.5f, 3.0f)
            Column {
                speeds.chunked(5).forEach { row ->
                    Row(
                        horizontalArrangement = Arrangement.spacedBy(6.dp),
                        modifier = Modifier.padding(vertical = 3.dp)
                    ) {
                        row.forEach { v ->
                            Box(Modifier.clickable { PlayerApi.act { svc -> svc.setSpeed(v) } }) {
                                SmallPill(fmtSpeed(v), active = store.settings.speed == v)
                            }
                        }
                    }
                }
            }
        }

        SoftCard(Modifier.padding(horizontal = 20.dp, vertical = 5.dp)) {
            Text(
                "字幕显示",
                fontSize = 15.sp,
                fontWeight = FontWeight.SemiBold,
                modifier = Modifier.padding(bottom = 12.dp)
            )
            OptionRow(
                listOf("sentence" to "逐句", "chapter" to "章节"),
                store.settings.subGranularity
            ) { update { it.copy(subGranularity = this) } }
            Spacer(Modifier.height(12.dp))
            SwitchRow(
                "字幕时间精确到毫秒",
                null,
                store.settings.preciseSubtitleTime
            ) { update { it.copy(preciseSubtitleTime = this) } }
        }

        SoftCard(Modifier.padding(horizontal = 20.dp, vertical = 5.dp)) {
            Text("字幕偏移", fontSize = 15.sp, fontWeight = FontWeight.SemiBold)
            Text(
                "早出现 +，晚出现 −",
                fontSize = 11.sp,
                color = InkMuted,
                modifier = Modifier.padding(top = 3.dp, bottom = 10.dp)
            )
            // 先落盘再交给播放服务：服务还没创建时设置页也能立刻看到数值变化
            fun setOffset(ms: Int) {
                val v = SubtitleOffset.clamp(ms)
                AppGraph.store.setSettings(
                    AppGraph.store.state.value.settings.copy(subtitleOffsetMs = v)
                )
                PlayerApi.act { it.setSubtitleOffset(v) }
            }
            // 按 store 里的最新值加减，连点不会因为重组滞后而丢步
            fun nudgeOffset(steps: Int) {
                setOffset(
                    AppGraph.store.state.value.settings.subtitleOffsetMs +
                        steps * SubtitleOffset.STEP_MS
                )
            }
            val offset = store.settings.subtitleOffsetMs
            Row(
                Modifier.fillMaxWidth(),
                verticalAlignment = Alignment.CenterVertically,
                horizontalArrangement = Arrangement.spacedBy(8.dp)
            ) {
                Box(Modifier.clickable { nudgeOffset(-1) }) {
                    SmallPill("−0.05 s")
                }
                Text(
                    SubtitleOffset.fmt(offset),
                    fontSize = 17.sp,
                    fontWeight = FontWeight.SemiBold,
                    color = InkPrimary,
                    modifier = Modifier.padding(horizontal = 2.dp)
                )
                Box(Modifier.clickable { nudgeOffset(1) }) {
                    SmallPill("+0.05 s")
                }
                Spacer(Modifier.weight(1f))
                Box(Modifier.clickable { setOffset(0) }) {
                    SmallPill("归零", active = offset != 0)
                }
            }
        }

        SoftCard(Modifier.padding(horizontal = 20.dp, vertical = 5.dp)) {
            Text(
                "循环",
                fontSize = 15.sp,
                fontWeight = FontWeight.SemiBold,
                modifier = Modifier.padding(bottom = 10.dp)
            )
            OptionRow(
                listOf(
                    "off" to "不循环",
                    "sentence" to "单句循环",
                    "chapter" to "章节循环",
                    "lesson" to "单曲循环",
                    "queue" to "列表循环"
                ),
                store.settings.loopMode
            ) {
                val mode = this
                PlayerApi.act { svc -> svc.setLoopMode(mode) }
            }
            Spacer(Modifier.height(14.dp))
            Text(
                "每句 / 每章读几遍",
                fontSize = 13.sp,
                fontWeight = FontWeight.SemiBold,
                modifier = Modifier.padding(bottom = 8.dp)
            )
            OptionRow(
                listOf(
                    "0" to "不限",
                    "2" to "2 遍",
                    "3" to "3 遍",
                    "5" to "5 遍",
                    "10" to "10 遍"
                ),
                store.settings.sentenceRepeat.toString()
            ) {
                val n = this.toIntOrNull() ?: 0
                PlayerApi.act { svc ->
                    svc.setSentenceRepeat(n)
                    // 调这个参数就是想循环，不必再让用户去上面切一次；
                    // 已经在章节循环时保持章模式，不要被改回单句。
                    if (store.settings.loopMode != "chapter") svc.setLoopMode("sentence")
                }
            }
        }

        SoftCard(Modifier.padding(horizontal = 20.dp, vertical = 5.dp)) {
            Text(
                "音轨",
                fontSize = 15.sp,
                fontWeight = FontWeight.SemiBold,
                modifier = Modifier.padding(bottom = 12.dp)
            )
            val variants = CourseHolder.course.units.flatMap { it.audio }
                .map { it.variant to it.label }.distinctBy { it.first }
            if (variants.size > 1) {
                OptionRow(variants, store.settings.variant) {
                    val chosen = this
                    PlayerApi.act { it.setVariant(chosen) }
                }
            } else {
                // 只有一个音轨时不给「单选项」，直接说明当前用的就是它
                Text(
                    variants.firstOrNull()?.second?.ifBlank { store.settings.variant }
                        ?: "当前课程包没有可用音轨",
                    fontSize = 13.sp,
                    color = InkPrimary
                )
            }
        }

        SoftCard(Modifier.padding(horizontal = 20.dp, vertical = 5.dp)) {
            Text("每日目标 · ${store.settings.goalMinutes} 分钟", fontSize = 15.sp, fontWeight = FontWeight.SemiBold)
            Slider(
                value = store.settings.goalMinutes.toFloat(),
                onValueChange = { v -> update { it.copy(goalMinutes = v.toInt()) } },
                valueRange = 5f..60f,
                steps = 10,
                modifier = Modifier.padding(top = 8.dp)
            )
        }

        SectionLabel("局域网 · 更新与日志")
        SoftCard(Modifier.padding(horizontal = 20.dp, vertical = 5.dp)) {
            val host = store.settings.lanHost
            val port = store.settings.lanPort
            Text(
                "当前版本 ${AppUpdater.currentVersionName(ctx)} (${AppUpdater.currentVersionCode(ctx)})",
                fontSize = 12.sp,
                color = InkMuted
            )
            Text(
                if (host.isBlank()) "资源站未连接" else "资源站 $host:$port",
                fontSize = 14.sp,
                fontWeight = FontWeight.SemiBold,
                modifier = Modifier.padding(top = 2.dp)
            )
            Text(
                "资源站地址在播单页右上角",
                fontSize = 11.sp,
                color = InkMuted,
                modifier = Modifier.padding(top = 4.dp)
            )
            Text(
                when {
                    syncStatus.running -> "正在同步学习进度…"
                    syncStatus.error != null -> "上次同步失败：${syncStatus.error}"
                    syncStatus.lastAt > 0L -> "上次同步：${fmtSyncTime(syncStatus.lastAt)}"
                    else -> "未同步"
                },
                fontSize = 11.sp,
                color = if (syncStatus.error != null) Color(0xFFB4571F) else InkMuted,
                modifier = Modifier.padding(top = 2.dp)
            )
            Text(
                LanNet.statusText(ctx),
                fontSize = 11.sp,
                color = if (LanNet.isOnWifi(ctx)) InkMuted else Color(0xFFB4571F),
                modifier = Modifier.padding(top = 2.dp)
            )
            if (host.isNotBlank() && LanNet.isOnWifi(ctx) && !LanNet.isLikelySameLan(ctx, host)) {
                Text(
                    "不在同一网段",
                    fontSize = 11.sp,
                    color = Color(0xFFB4571F),
                    modifier = Modifier.padding(top = 2.dp)
                )
            }
            val canTap = !netBusy && host.isNotBlank()
            Row(
                Modifier.padding(top = 8.dp),
                horizontalArrangement = Arrangement.spacedBy(4.dp),
                verticalAlignment = Alignment.CenterVertically
            ) {
                TextButton(
                    enabled = canTap,
                    onClick = {
                        netBusy = true
                        netMsg = "正在上传日志…"
                        scope.launch {
                            RemoteLog.log("Settings", "manual upload")
                            netMsg = RemoteLog.uploadSnapshot(ctx, host, port, "设置页手动上传")
                                .fold(
                                    onSuccess = { "已上传：$it（把编号发我即可）" },
                                    onFailure = { "上传失败：${it.message ?: "检查资源站地址"}" }
                                )
                            netBusy = false
                        }
                    }
                ) { Text("上传日志") }
                TextButton(
                    enabled = canTap && !syncStatus.running,
                    onClick = {
                        netBusy = true
                        netMsg = "正在同步学习进度…"
                        scope.launch {
                            netMsg = ProgressSync.sync(ctx, force = true).fold(
                                onSuccess = { "学习进度已同步" },
                                onFailure = { "同步失败：${it.message ?: "检查资源站地址"}" }
                            )
                            netBusy = false
                        }
                    }
                ) { Text(if (syncStatus.running) "同步中…" else "同步进度") }
            }
            Text(
                "复现问题后点「上传日志」，把编号发我。",
                fontSize = 11.sp,
                color = InkMuted,
                modifier = Modifier.padding(top = 6.dp)
            )
            netMsg?.let {
                Text(it, fontSize = 11.sp, color = InkMuted, modifier = Modifier.padding(top = 6.dp))
            }
        }

    }
}

@Composable
private fun OptionRow(options: List<Pair<String, String>>, selected: String, onPick: String.() -> Unit) {
    Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
        options.forEach { (key, label) ->
            Box(Modifier.clickable { onPick(key) }) {
                SmallPill(label, active = selected == key)
            }
        }
    }
}

@Composable
private fun SwitchRow(title: String, desc: String?, checked: Boolean, onChange: Boolean.() -> Unit) {
    Row(verticalAlignment = Alignment.CenterVertically) {
        Column(Modifier.weight(1f)) {
            Text(title, fontSize = 14.sp, fontWeight = FontWeight.SemiBold)
            if (desc != null) {
                Text(desc, fontSize = 11.sp, color = InkMuted, modifier = Modifier.padding(top = 2.dp))
            }
        }
        Spacer(Modifier.width(8.dp))
        Switch(checked = checked, onCheckedChange = { onChange(it) })
    }
}

// ---------------- 缓存管理 ----------------
