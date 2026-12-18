package com.lingua.app.ui.screens

import androidx.compose.foundation.background
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.PaddingValues
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.LazyRow
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.automirrored.filled.PlaylistPlay
import androidx.compose.material.icons.filled.Add
import androidx.compose.material.icons.filled.Delete
import androidx.compose.material.icons.filled.Settings
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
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
import com.lingua.app.data.store.Ref
import com.lingua.app.data.store.StoreState
import com.lingua.app.player.PlayState
import com.lingua.app.player.PlayerApi
import com.lingua.app.ui.NavState
import com.lingua.app.ui.PageHeader
import com.lingua.app.ui.SectionLabel
import com.lingua.app.ui.SoftCard
import com.lingua.app.ui.theme.Brand
import com.lingua.app.ui.theme.InkMuted
import com.lingua.app.ui.theme.InkPrimary

private fun playlistScope(id: String) = if (id == "recent") "learn" else "pl:$id"

@Composable
fun PlaylistScreen(nav: NavState, store: StoreState, play: PlayState) {
    var showCreate by remember { mutableStateOf(false) }
    var newName by remember { mutableStateOf("") }
    var addTo by remember { mutableStateOf<String?>(null) }
    var pendingDelete by remember { mutableStateOf<String?>(null) }
    var addCourseId by remember { mutableStateOf("") }
    val courses = remember(store.playlists) { AppGraph.registry.all() }
    val recent = visibleRecent(store)
    val playingId = play.playScope.removePrefix("pl:")

    Column(Modifier.fillMaxSize()) {
        PageHeader(
            title = "播单",
            actions = {
                IconButton(onClick = { showCreate = true }) {
                    Icon(Icons.Default.Add, "新建播单", tint = Brand)
                }
                IconButton(onClick = { nav.go(com.lingua.app.ui.Screen.Library) }) {
                    Icon(Icons.Default.Settings, "管理教材", tint = InkMuted)
                }
            }
        )

        LazyColumn(Modifier.fillMaxSize()) {
            item { SectionLabel("最近播放", "${recent.size} 条") }
            item {
                PlaylistCard(
                    name = "最近播放",
                    count = recent.size,
                    subtitle = "范围：${recentRangeLabel(store.settings.recentRange)}",
                    playing = playingId == "recent",
                    onOpen = { nav.goPlaylistDetail("recent") },
                    onPlay = {
                        if (recent.isNotEmpty()) {
                            PlayerApi.act {
                                it.setQueue(
                                    recent.map { r -> Ref(r.second, -1, r.first) },
                                    0, "最近播放", "learn"
                                )
                                nav.openPlayer()
                            }
                        }
                    }
                )
            }

            item { Spacer(Modifier.height(8.dp)) }
            item { SectionLabel("教材", "${courses.size} 门") }
            items(courses, key = { "course-${it.id}" }) { entry ->
                val id = "course-${entry.id}"
                val pkg = AppGraph.registry.get(entry.id)
                val heard = pkg?.units?.count {
                    playlistSeg(store, id, entry.id, it.id) > 0
                } ?: 0
                PlaylistCard(
                    name = entry.title,
                    count = pkg?.units?.size ?: 0,
                    subtitle = "已听 $heard 课",
                    playing = playingId == id,
                    onOpen = { nav.goPlaylistDetail(id) },
                    onPlay = {
                        val refs = pkg?.units?.map { Ref(it.id, -1, entry.id) }.orEmpty()
                        if (refs.isNotEmpty()) {
                            PlayerApi.act {
                                it.setQueue(refs, 0, entry.title, playlistScope(id))
                                nav.openPlayer()
                            }
                        }
                    }
                )
            }

            item { Spacer(Modifier.height(8.dp)) }
            item { SectionLabel("我的播单", "${store.playlists.size} 个") }
            if (store.playlists.isEmpty()) {
                item {
                    Text(
                        "还没有播单",
                        fontSize = 12.sp,
                        color = InkMuted,
                        modifier = Modifier.padding(horizontal = 20.dp, vertical = 8.dp)
                    )
                }
            }
            items(store.playlists, key = { it.id }) { pl ->
                val heard = pl.refs.count { playlistSeg(store, pl.id, it.courseId, it.unitId) > 0 }
                PlaylistCard(
                    name = pl.name,
                    count = pl.refs.size,
                    subtitle = "已听 $heard 条",
                    playing = playingId == pl.id,
                    onOpen = { nav.goPlaylistDetail(pl.id) },
                    onPlay = {
                        if (pl.refs.isNotEmpty()) {
                            PlayerApi.act {
                                it.setQueue(pl.refs, 0, "播单 · ${pl.name}", playlistScope(pl.id))
                                nav.openPlayer()
                            }
                        }
                    },
                    onAdd = {
                        addCourseId = courses.firstOrNull()?.id ?: CourseHolder.course.id
                        addTo = pl.id
                    },
                    onDelete = { pendingDelete = pl.id }
                )
            }
            item { Spacer(Modifier.height(24.dp)) }
        }
    }

    if (showCreate) {
        AlertDialog(
            onDismissRequest = { showCreate = false },
            title = { Text("新建播单") },
            text = {
                OutlinedTextField(
                    value = newName,
                    onValueChange = { newName = it },
                    singleLine = true,
                    placeholder = { Text("例如：通勤精听") },
                    modifier = Modifier.fillMaxWidth()
                )
            },
            confirmButton = {
                TextButton(onClick = {
                    if (newName.isNotBlank()) AppGraph.store.createPlaylist(newName.trim())
                    newName = ""
                    showCreate = false
                }) { Text("创建") }
            },
            dismissButton = { TextButton(onClick = { showCreate = false }) { Text("取消") } }
        )
    }

    if (addTo != null) {
        val target = addTo!!
        val pkg = AppGraph.registry.get(addCourseId) ?: CourseHolder.course
        AlertDialog(
            onDismissRequest = { addTo = null },
            title = { Text("添加课程到播单") },
            text = {
                Column {
                    LazyRow(
                        horizontalArrangement = Arrangement.spacedBy(6.dp),
                        contentPadding = PaddingValues(bottom = 8.dp)
                    ) {
                        items(courses, key = { it.id }) { entry ->
                            val active = entry.id == addCourseId
                            Text(
                                entry.title,
                                fontSize = 11.sp,
                                maxLines = 1,
                                color = if (active) Color.White else InkPrimary,
                                modifier = Modifier
                                    .clip(RoundedCornerShape(999.dp))
                                    .background(if (active) Brand else Color(0xFFF1F2F8))
                                    .clickable { addCourseId = entry.id }
                                    .padding(horizontal = 10.dp, vertical = 6.dp)
                            )
                        }
                    }
                    LazyColumn(Modifier.heightIn(max = 340.dp)) {
                        items(pkg.units, key = { it.id }) { u ->
                            Row(
                                Modifier
                                    .fillMaxWidth()
                                    .clickable {
                                        AppGraph.store.addToPlaylist(target, Ref(u.id, -1, pkg.id))
                                        addTo = null
                                    }
                                    .padding(vertical = 10.dp, horizontal = 4.dp),
                                verticalAlignment = Alignment.CenterVertically,
                                horizontalArrangement = Arrangement.SpaceBetween
                            ) {
                                Column(Modifier.weight(1f)) {
                                    Text(u.title, fontSize = 13.sp, maxLines = 1)
                                    Text(u.lessonLabel, fontSize = 10.sp, color = InkMuted)
                                }
                                Icon(Icons.Default.Add, null, tint = Brand, modifier = Modifier.size(18.dp))
                            }
                        }
                    }
                }
            },
            confirmButton = { TextButton(onClick = { addTo = null }) { Text("关闭") } }
        )
    }

    pendingDelete?.let { id ->
        val name = store.playlists.firstOrNull { it.id == id }?.name ?: "这个播单"
        AlertDialog(
            onDismissRequest = { pendingDelete = null },
            title = { Text("删除播单") },
            text = { Text("「$name」会从列表里移除，里面的课程与学习记录不受影响。") },
            confirmButton = {
                TextButton(onClick = {
                    AppGraph.store.deletePlaylist(id)
                    pendingDelete = null
                }) { Text("删除") }
            },
            dismissButton = { TextButton(onClick = { pendingDelete = null }) { Text("取消") } }
        )
    }
}

@Composable
private fun PlaylistCard(
    name: String,
    count: Int,
    subtitle: String,
    playing: Boolean,
    onOpen: () -> Unit,
    onPlay: () -> Unit,
    onAdd: (() -> Unit)? = null,
    onDelete: (() -> Unit)? = null
) {
    SoftCard(
        Modifier
            .padding(horizontal = 20.dp, vertical = 5.dp)
            .clickable { onOpen() }
    ) {
        Row(verticalAlignment = Alignment.CenterVertically) {
            Column(Modifier.weight(1f)) {
                Row(verticalAlignment = Alignment.CenterVertically) {
                    Text(name, fontSize = 15.sp, fontWeight = FontWeight.SemiBold, color = InkPrimary)
                    if (playing) {
                        Spacer(Modifier.size(6.dp))
                        Text(
                            "正在播",
                            fontSize = 10.sp,
                            color = Brand,
                            fontWeight = FontWeight.SemiBold,
                            modifier = Modifier
                                .clip(RoundedCornerShape(999.dp))
                                .background(Color(0xFFEDEEFC))
                                .padding(horizontal = 6.dp, vertical = 2.dp)
                        )
                    }
                }
                Text("$count 条", fontSize = 11.sp, color = InkMuted)
                Text(subtitle, fontSize = 10.sp, color = InkMuted)
            }
            IconButton(onClick = onPlay) {
                Icon(Icons.AutoMirrored.Filled.PlaylistPlay, "立即播放", tint = Brand)
            }
            if (onAdd != null) {
                IconButton(onClick = onAdd) { Icon(Icons.Default.Add, "添加课程", tint = InkMuted) }
            }
            if (onDelete != null) {
                IconButton(onClick = onDelete) {
                    Icon(Icons.Default.Delete, "删除播单", tint = InkMuted, modifier = Modifier.size(19.dp))
                }
            }
        }
    }
}
