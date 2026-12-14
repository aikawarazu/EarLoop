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
import androidx.compose.material.icons.filled.ChevronRight
import androidx.compose.material.icons.filled.Delete
import androidx.compose.material.icons.filled.Download
import androidx.compose.material.icons.filled.Settings
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.Button
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.LinearProgressIndicator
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
import com.lingua.app.data.store.AppGraph
import com.lingua.app.data.store.mergedDaily
import com.lingua.app.ui.NavState
import com.lingua.app.ui.PageHeader
import com.lingua.app.ui.SoftCard
import com.lingua.app.ui.theme.Brand
import com.lingua.app.ui.theme.InkMuted
import com.lingua.app.ui.theme.InkPrimary
import kotlinx.coroutines.launch

@Composable
fun AboutScreen(nav: NavState) {
    val course = CourseHolder.course
    Column(
        Modifier
            .fillMaxSize()
            .verticalScroll(rememberScrollState())
            .padding(bottom = 24.dp)
    ) {
        PageHeader(
            title = "关于内容",
            subtitle = "教材零加工 · 内容自备",
            onBack = { nav.back() }
        )
        SoftCard(Modifier.padding(horizontal = 20.dp, vertical = 5.dp)) {
            InfoRow("课程包", "data_courses_nce1.json（原样内置，未改写）")
            InfoRow("标识", "${course.id} · schemaVersion ${course.schemaVersion}")
            InfoRow("教材", "${course.title} · ${course.subtitle} · ${course.level}")
            InfoRow("单元数", "${course.units.size} 课")
            InfoRow("音频来源", course.audioNote)
            InfoRow("许可", course.license)
        }
        Spacer(Modifier.height(10.dp))
        SoftCard(Modifier.padding(horizontal = 20.dp, vertical = 5.dp)) {
            Text("工作方式", fontSize = 15.sp, fontWeight = FontWeight.SemiBold)
            Spacer(Modifier.height(10.dp))
            Bullet("App 不生产、不转换、不重新生成教材；只读取这份课程包。")
            Bullet("音频与 LRC 按课程包里的地址按需获取，原样缓存到应用私有目录。")
            Bullet("已缓存的课断网也能播；未缓存的课需要联网。")
            Bullet("学习记录、收藏、播单全部留在本机，播单只存来源引用。")
            Bullet("锁屏与通知栏使用系统 MediaSession / MediaMetadata，应用不自绘。")
        }
        Spacer(Modifier.height(10.dp))
        SoftCard(Modifier.padding(horizontal = 20.dp, vertical = 5.dp)) {
            Text("恢复内置课程", fontSize = 15.sp, fontWeight = FontWeight.SemiBold)
            Text(
                "内置课程被移除后只是隐藏，学习记录仍在。点下面按钮恢复显示。",
                fontSize = 11.sp,
                color = InkMuted
            )
            Button(onClick = {
                val s = AppGraph.store.state.value.settings
                if (s.hiddenBuiltIn) {
                    AppGraph.store.setSettings(s.copy(hiddenBuiltIn = false))
                }
            }) { Text("恢复内置课程") }
        }
        Spacer(Modifier.height(10.dp))
        Text(
            "教材内容版权归原作者，仅供个人学习使用；本应用不托管、不打包、不再分发音频本体。",
            fontSize = 11.sp,
            color = InkMuted,
            modifier = Modifier.padding(horizontal = 20.dp)
        )
    }
}

@Composable
private fun InfoRow(k: String, v: String) {
    Column(Modifier.padding(vertical = 5.dp)) {
        Text(k, fontSize = 11.sp, color = InkMuted)
        Text(v, fontSize = 13.sp, color = InkPrimary, modifier = Modifier.padding(top = 2.dp))
    }
}

@Composable
private fun Bullet(text: String) {
    Row(Modifier.padding(vertical = 4.dp)) {
        Text("· ", color = Brand, fontSize = 13.sp)
        Text(text, fontSize = 13.sp, color = InkPrimary, modifier = Modifier.weight(1f))
    }
}

internal fun fmtSyncTime(ms: Long): String =
    java.text.SimpleDateFormat("MM-dd HH:mm", java.util.Locale.US)
        .format(java.util.Date(ms))
