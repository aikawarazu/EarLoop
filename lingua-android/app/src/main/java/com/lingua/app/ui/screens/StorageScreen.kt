package com.lingua.app.ui.screens

import androidx.compose.foundation.background
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Column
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
import androidx.compose.material.icons.filled.Delete
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableIntStateOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import com.lingua.app.data.store.StorageItem
import com.lingua.app.data.store.StorageScanner
import com.lingua.app.ui.NavState
import com.lingua.app.ui.PageHeader
import com.lingua.app.ui.SectionLabel
import com.lingua.app.ui.SoftCard
import com.lingua.app.ui.theme.Brand
import com.lingua.app.ui.theme.InkMuted
import com.lingua.app.ui.theme.InkPrimary

/**
 * 存储空间查看：按写入方分项显示占用，点开看具体文件，可删除临时残留与更新包。
 * 「课程包」「音频缓存」的删除走各自的业务入口，避免绕过注册表/播放器状态。
 */
@Composable
fun StorageScreen(nav: NavState) {
    val ctx = LocalContext.current
    var revision by remember { mutableIntStateOf(0) }
    val report = remember(revision) { StorageScanner.scan(ctx) }
    var expanded by remember { mutableStateOf<String?>(null) }
    var confirm by remember { mutableStateOf<Pair<StorageItem, String>?>(null) }

    Column(Modifier.fillMaxSize()) {
        PageHeader(
            title = "存储空间",
            subtitle = "共 ${formatBytes(report.totalBytes)} · ${report.items.sumOf { it.fileCount }} 个文件",
            onBack = { nav.back() },
        )

        LazyColumn(Modifier.fillMaxSize()) {
            item { SectionLabel("占用分项", formatBytes(report.totalBytes)) }
            items(report.items, key = { it.name }) { item ->
                val isOpen = expanded == item.name
                SoftCard(
                    Modifier.padding(horizontal = 20.dp, vertical = 4.dp),
                    onClick = { expanded = if (isOpen) null else item.name }
                ) {
                    Row(verticalAlignment = Alignment.CenterVertically) {
                        Column(Modifier.weight(1f)) {
                            Text(item.name, fontSize = 14.sp, fontWeight = FontWeight.SemiBold)
                            Text(
                                "${formatBytes(item.bytes)} · ${item.fileCount} 个文件",
                                fontSize = 11.sp, color = InkMuted
                            )
                        }
                        Text(
                            if (isOpen) "收起" else "查看",
                            fontSize = 12.sp, color = Brand,
                            modifier = Modifier.padding(end = 8.dp)
                        )
                    }
                    if (isOpen) {
                        Spacer(Modifier.height(10.dp))
                        Text(item.hint, fontSize = 11.sp, color = InkMuted)
                        Spacer(Modifier.height(8.dp))
                        val children = remember(revision, item.name) { StorageScanner.children(item) }
                        if (children.isEmpty()) {
                            Text("没有可列出的文件", fontSize = 11.sp, color = InkMuted)
                        } else {
                            children.forEach { child ->
                                Row(
                                    Modifier.fillMaxWidth().padding(vertical = 3.dp),
                                    verticalAlignment = Alignment.CenterVertically
                                ) {
                                    Text(
                                        child.name,
                                        fontSize = 11.sp,
                                        color = InkPrimary,
                                        maxLines = 1,
                                        modifier = Modifier.weight(1f)
                                    )
                                    Text(formatBytes(child.bytes), fontSize = 11.sp, color = InkMuted)
                                    if (item.name in setOf("临时残留", "更新包")) {
                                        IconButton(
                                            onClick = { confirm = child to child.name },
                                            modifier = Modifier.size(32.dp)
                                        ) {
                                            Icon(Icons.Default.Delete, "删除 ${child.name}", tint = InkMuted)
                                        }
                                    }
                                }
                            }
                        }
                        if (item.name in setOf("临时残留", "更新包") && children.isNotEmpty()) {
                            TextButton(onClick = {
                                confirm = item to "全部「${item.name}」"
                            }) { Text("清空${item.name}", fontSize = 11.sp) }
                        }
                    }
                }
            }
            item { Spacer(Modifier.height(24.dp)) }
        }
    }

    confirm?.let { (target, label) ->
        AlertDialog(
            onDismissRequest = { confirm = null },
            title = { Text("删除 $label") },
            text = { Text("删除后不可恢复。课程包与已缓存媒体请在「缓存管理」或教材库里删除。") },
            confirmButton = {
                TextButton(onClick = {
                    StorageScanner.delete(target.dir)
                    confirm = null
                    revision++
                }) { Text("删除") }
            },
            dismissButton = {
                TextButton(onClick = { confirm = null }) { Text("取消") }
            }
        )
    }
}
