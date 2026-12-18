package com.lingua.app.ui.screens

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
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.filled.Add
import androidx.compose.material.icons.filled.Delete
import androidx.compose.material3.Button
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.Switch
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import com.lingua.app.data.net.FeedbackApi
import com.lingua.app.data.store.AppGraph
import com.lingua.app.data.store.Feedback
import com.lingua.app.data.store.StoreState
import com.lingua.app.ui.NavState
import com.lingua.app.ui.PageHeader
import com.lingua.app.ui.SoftCard
import com.lingua.app.ui.UiToast
import com.lingua.app.ui.theme.Brand
import com.lingua.app.ui.theme.InkMuted
import com.lingua.app.ui.theme.InkPrimary
import kotlinx.coroutines.launch
import java.text.SimpleDateFormat
import java.util.Date
import java.util.Locale

private val FB_TIME = SimpleDateFormat("MM-dd HH:mm", Locale.getDefault())

internal fun feedbackStatusLabel(status: String): String = when (status) {
    "draft" -> "草稿"
    "pending" -> "待提交"
    "sent" -> "已提交"
    "read" -> "已读"
    "resolved" -> "已解决"
    else -> status
}

@Composable
fun FeedbackScreen(nav: NavState, store: StoreState) {
    Column(Modifier.fillMaxSize()) {
        PageHeader(
            title = "意见反馈",
            subtitle = "共 ${store.feedbacks.size} 条",
            onBack = { nav.back() },
            actions = {
                IconButton(onClick = { nav.goFeedbackEdit(null) }) {
                    Icon(Icons.Default.Add, "写反馈", tint = Brand)
                }
            }
        )
        if (store.feedbacks.any { it.status == "pending" }) {
            Text(
                "离线已存本机",
                fontSize = 11.sp,
                color = Color(0xFFB26A00),
                modifier = Modifier.padding(horizontal = 20.dp, vertical = 6.dp)
            )
        }
        LazyColumn(Modifier.fillMaxSize().padding(horizontal = 20.dp)) {
            items(store.feedbacks.sortedByDescending { it.updatedAt }, key = { it.id }) { f ->
                SoftCard(
                    Modifier.padding(vertical = 5.dp),
                    onClick = { nav.goFeedbackEdit(f.id) }
                ) {
                    Row(verticalAlignment = Alignment.CenterVertically) {
                        Column(Modifier.weight(1f)) {
                            Text(
                                f.text.ifBlank { "（空反馈）" },
                                fontSize = 13.sp,
                                fontWeight = FontWeight.SemiBold,
                                color = InkPrimary,
                                maxLines = 2
                            )
                            Spacer(Modifier.height(4.dp))
                            Text(
                                "${FB_TIME.format(Date(f.updatedAt))} · ${feedbackStatusLabel(f.status)}" +
                                    if (f.reply.isNotBlank()) " · 回复：${f.reply}" else "",
                                fontSize = 11.sp,
                                color = InkMuted
                            )
                        }
                        IconButton(onClick = { AppGraph.store.deleteFeedback(f.id) }) {
                            Icon(
                                Icons.Default.Delete,
                                "删除反馈",
                                tint = InkMuted,
                                modifier = Modifier.size(18.dp)
                            )
                        }
                    }
                }
            }
        }
    }
}

@Composable
fun FeedbackEditScreen(nav: NavState, store: StoreState, feedbackId: String?) {
    val existing = store.feedbacks.firstOrNull { it.id == feedbackId }
    var text by remember(feedbackId) { mutableStateOf(existing?.text.orEmpty()) }
    var contact by remember(feedbackId) { mutableStateOf(existing?.contact.orEmpty()) }
    var withDiag by remember(feedbackId) { mutableStateOf(existing?.withDiag ?: true) }
    val scope = rememberCoroutineScope()
    val ctx = LocalContext.current

    Column(Modifier.fillMaxSize()) {
        PageHeader(title = if (existing == null) "写反馈" else "编辑反馈", onBack = { nav.back() })
        Column(Modifier.fillMaxSize().padding(horizontal = 20.dp)) {
            OutlinedTextField(
                value = text,
                onValueChange = { text = it },
                label = { Text("遇到了什么问题？") },
                modifier = Modifier.fillMaxWidth().height(160.dp)
            )
            Spacer(Modifier.height(12.dp))
            OutlinedTextField(
                value = contact,
                onValueChange = { contact = it },
                label = { Text("联系方式（可选）") },
                singleLine = true,
                modifier = Modifier.fillMaxWidth()
            )
            Spacer(Modifier.height(12.dp))
            Row(verticalAlignment = Alignment.CenterVertically) {
                Text("附带诊断信息", fontSize = 14.sp, color = InkPrimary, modifier = Modifier.weight(1f))
                Switch(checked = withDiag, onCheckedChange = { withDiag = it })
            }
            Text(
                "不含字幕正文与文件名",
                fontSize = 11.sp,
                color = InkMuted
            )
            Spacer(Modifier.height(20.dp))
            Button(
                onClick = {
                    if (text.isBlank()) {
                        UiToast.show("先写点内容吧")
                        return@Button
                    }
                    val now = System.currentTimeMillis()
                    val item = (existing ?: Feedback(id = "fb-$now", text = "", createdAt = now)).copy(
                        text = text.trim(),
                        contact = contact.trim(),
                        withDiag = withDiag,
                        updatedAt = now,
                        status = if (existing?.status == "sent") "sent" else "pending"
                    )
                    AppGraph.store.saveFeedback(item)
                    scope.launch {
                        val result = FeedbackApi.submit(
                            ctx, store.settings.lanHost, store.settings.lanPort,
                            item, "FeedbackEdit"
                        )
                        val saved = result.getOrNull()
                        if (saved != null) {
                            AppGraph.store.saveFeedback(saved.copy(status = "sent"))
                            UiToast.show("已提交")
                        } else {
                            AppGraph.store.saveFeedback(item.copy(status = "pending"))
                            UiToast.show("离线已存本机")
                        }
                        nav.back()
                    }
                },
                modifier = Modifier.fillMaxWidth()
            ) { Text("保存并提交") }
        }
    }
}
