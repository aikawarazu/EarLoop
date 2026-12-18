package com.lingua.app.ui.screens

import androidx.activity.compose.rememberLauncherForActivityResult
import androidx.activity.result.contract.ActivityResultContracts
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
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.text.KeyboardOptions
import androidx.compose.foundation.verticalScroll
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.filled.CheckCircle
import androidx.compose.material.icons.filled.Delete
import androidx.compose.material.icons.filled.Download
import androidx.compose.material.icons.filled.RadioButtonUnchecked
import androidx.compose.material.icons.filled.Refresh
import androidx.compose.material.icons.filled.Search
import androidx.compose.material.icons.filled.Wifi
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.Button
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.LinearProgressIndicator
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.Switch
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.collectAsState
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableIntStateOf
import androidx.compose.runtime.mutableLongStateOf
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
import androidx.compose.ui.text.input.KeyboardType
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import com.lingua.app.data.course.CourseEntry
import com.lingua.app.data.course.CourseHolder
import com.lingua.app.data.course.ImportReport
import com.lingua.app.data.course.ImportedCourse
import com.lingua.app.data.course.RemoteSource
import com.lingua.app.data.net.LanCourse
import com.lingua.app.data.net.LanIndex
import com.lingua.app.data.net.LanNet
import com.lingua.app.data.net.LanServer
import com.lingua.app.data.store.AppGraph
import com.lingua.app.data.store.StoreState
import com.lingua.app.player.PlaybackBus
import com.lingua.app.player.PlayerApi
import com.lingua.app.ui.ImportIntent
import com.lingua.app.ui.NavState
import com.lingua.app.ui.PageHeader
import com.lingua.app.ui.SectionLabel
import com.lingua.app.ui.SoftCard
import com.lingua.app.ui.theme.Brand
import com.lingua.app.ui.theme.InkMuted
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.Job
import kotlinx.coroutines.ensureActive
import kotlinx.coroutines.launch

@Composable
fun ImportScreen(
    nav: NavState,
    store: StoreState,
    intent: ImportIntent = ImportIntent.Update
) {
    val ctx = LocalContext.current
    val scope = rememberCoroutineScope()
    var refresh by remember { mutableIntStateOf(0) }
    var url by remember { mutableStateOf("") }
    var message by remember { mutableStateOf<String?>(null) }
    var importedId by remember { mutableStateOf<String?>(null) }
    var pendingOverwrite by remember { mutableStateOf<Pair<List<LanCourse>, Boolean>?>(null) }
    var overwriteApproved by remember { mutableStateOf(false) }
    var busy by remember { mutableStateOf(false) }
    var lanJob by remember { mutableStateOf<Job?>(null) }
    // 默认只更新课程信息和字幕，音频按需播放；需要离线再打开。
    var cacheAudio by remember { mutableStateOf(false) }

    var host by remember { mutableStateOf(store.settings.lanHost) }
    var port by remember { mutableStateOf(store.settings.lanPort.toString()) }
    var lanIndex by remember { mutableStateOf<LanIndex?>(null) }
    var lanLoading by remember { mutableStateOf(false) }
    var selectedLan by remember { mutableStateOf(setOf<String>()) }
    var lanStep by remember { mutableStateOf("") }
    var lanBytes by remember { mutableLongStateOf(0L) }
    var pendingDelete by remember { mutableStateOf<CourseEntry?>(null) }
    var subtitleTarget by remember { mutableStateOf<CourseEntry?>(null) }
    var zipTarget by remember { mutableStateOf<CourseEntry?>(null) }
    var scanning by remember { mutableStateOf(false) }
    var found by remember { mutableStateOf<List<LanServer>>(emptyList()) }

    val listRev by AppGraph.registry.listRevision.collectAsState()
    val entries = remember(refresh, listRev) { AppGraph.registry.all() }
    val prefetchJob by AppGraph.prefetch.job.collectAsState()

    val picker = rememberLauncherForActivityResult(ActivityResultContracts.OpenMultipleDocuments()) { uris ->
        if (uris.isNullOrEmpty()) return@rememberLauncherForActivityResult
        busy = true
        scope.launch {
            val report = AppGraph.registry.importUris(uris)
            message = formatReport(report)
            refresh++
            busy = false
        }
    }

    val zipPicker = rememberLauncherForActivityResult(ActivityResultContracts.OpenDocument()) { uri ->
        val target = zipTarget
        zipTarget = null
        if (uri == null || target == null) return@rememberLauncherForActivityResult
        busy = true
        scope.launch {
            val result = AppGraph.registry.updateSubtitlesFromZip(uri, target.id)
            message = result.fold(
                onSuccess = {
                    "已从课程包更新「${it.courseTitle}」${it.units} 课字幕（${it.files} 个文件）"
                },
                onFailure = { "字幕更新失败：${it.message}" }
            )
            refresh++
            busy = false
            if (result.isSuccess) PlayerApi.act { svc -> svc.reloadSubtitles() }
        }
    }

    /** 按候选顺序试连，第一个能拉到清单的胜出；成功就把实际地址记回设置。 */
    fun connectTo(candidates: List<String>, targetPort: Int, quiet: Boolean = false) {
        val targets = candidates.map { it.trim() }.filter { it.isNotEmpty() }.distinct()
        if (targets.isEmpty()) return
        lanLoading = true
        scope.launch {
            var okHost: String? = null
            var got: LanIndex? = null
            var err = "连接失败"
            for (target in targets) {
                AppGraph.lan.probe(target, targetPort).fold(
                    onSuccess = { okHost = target; got = it },
                    onFailure = { err = it.message ?: err }
                )
                if (got != null) break
            }
            val index = got
            val hit = okHost
            if (index != null && hit != null) {
                host = hit
                port = targetPort.toString()
                AppGraph.store.setSettings(
                    AppGraph.store.state.value.settings.copy(lanHost = hit, lanPort = targetPort)
                )
                lanIndex = index
                selectedLan = index.courses.map { c -> c.key }.toSet()
                // 记录服务端最新 rev：教材库据此显示“有更新”徽标
                val installed = AppGraph.registry.all().associateBy { it.id }
                index.courses.forEach { c ->
                    if (c.rev.isNotBlank() && installed.containsKey(c.id)) {
                        AppGraph.registry.noteLatest(
                            c.id,
                            RemoteSource(
                                path = c.path, kind = c.kind, title = c.title,
                                rev = c.rev, mediaKind = c.mediaKind,
                                unitAliases = c.unitAliases
                            )
                        )
                    }
                }
                val updates = AppGraph.registry.all().count { it.hasUpdate }
                message = "已连接「${index.name}」，${index.courses.size} 个课程包" +
                    if (updates > 0) " · $updates 个有更新" else " · 已是最新"
            } else {
                lanIndex = null
                message = if (quiet) "自动连接失败：$err" else "连不上：$err（确认电脑服务在跑、IP 与端口正确）"
            }
            lanLoading = false
        }
    }

    fun runLanImport(courses: List<LanCourse>, withAudio: Boolean) {
        if (courses.isEmpty()) return
        if (lanJob?.isActive == true) return
        val duplicates = courses.filter { c -> entries.any { it.id == c.id } }
        if (duplicates.isNotEmpty() && !overwriteApproved) {
            pendingOverwrite = courses to withAudio
            return
        }
        overwriteApproved = false
        busy = true
        lanJob = scope.launch {
            val ok = mutableListOf<String>()
            val bad = mutableListOf<String>()
            val bytesTrack = java.util.concurrent.atomic.AtomicLong(0L)
            try {
                courses.forEachIndexed { index, course ->
                    ensureActive()
                    lanStep = "(${index + 1}/${courses.size}) ${course.title}"
                    lanBytes = 0L
                    bytesTrack.set(0L)
                    val targetPort = port.toIntOrNull() ?: LAN_DEFAULT_PORT
                    val report: ImportReport = try {
                        if (course.isZip) {
                            val report = AppGraph.lan.openStream(course, host, targetPort) { bytes ->
                                if (bytes - bytesTrack.get() > 1_048_576L) {
                                    bytesTrack.set(bytes)
                                    lanBytes = bytes
                                }
                            }.use { stream -> AppGraph.registry.importZip(stream, course.title) }
                            val remote = RemoteSource(
                                path = course.path, kind = "zip", title = course.title,
                                rev = course.rev, latestRev = course.rev,
                                mediaKind = course.mediaKind
                            )
                            report.imported.forEach {
                                AppGraph.registry.rememberRemote(it.pkg.id, remote)
                            }
                            report
                        } else {
                            val catalog = course.isCatalog
                            val text = if (catalog) {
                                AppGraph.lan.fetchCatalogCourse(course, host, targetPort)
                            } else {
                                AppGraph.lan.fetchCourseJson(course, host, targetPort)
                            }
                            // 相对路径按入口 JSON 所在的 URL 目录解析；catalog 的入口在 OSS 上
                            val base = if (course.path.startsWith("http://") ||
                                course.path.startsWith("https://")
                            ) {
                                course.path.substringBeforeLast('/')
                            } else {
                                AppGraph.lan.baseUrl(host, targetPort) + "/" +
                                    course.path.substringBeforeLast('/', "")
                            }
                            val remote = RemoteSource(
                                baseUrl = base.trimEnd('/'), path = course.path,
                                kind = if (catalog) "catalog" else "json",
                                title = course.title, rev = course.rev, latestRev = course.rev,
                                mediaKind = course.mediaKind, unitAliases = course.unitAliases
                            )
                            val result = AppGraph.registry.importText(
                                text, null, remote.baseUrl, remote
                            )
                            ImportReport(
                                imported = result.getOrNull()?.let { listOf(ImportedCourse(it)) } ?: emptyList(),
                                errors = result.exceptionOrNull()
                                    ?.let { listOf("${course.title}：${it.message ?: "导入失败"}") }
                                    ?: emptyList()
                            )
                        }
                    } catch (e: CancellationException) {
                        throw e
                    } catch (e: Exception) {
                        ImportReport(errors = listOf("${course.title}：${e.message ?: "下载失败"}"))
                    }
                    ensureActive()
                    ok += report.imported.map { it.pkg.title }
                    bad += report.errors
                    // 导入后局域网清单仍保留旧 title；用刚落地的 course.json 覆盖，
                    // 避免用户改名后已安装课程已是新名字、资源站列表却还是旧名字。
                    report.imported.forEach { imported ->
                        val pkg = imported.pkg
                        importedId = pkg.id
                        lanIndex = lanIndex?.let { index ->
                            index.copy(courses = index.courses.map { course ->
                                if (course.id == pkg.id) {
                                    course.copy(
                                        title = pkg.title,
                                        seriesTitle = pkg.seriesTitle.ifBlank { pkg.title }
                                    )
                                } else {
                                    course
                                }
                            })
                        }
                    }
                    report.imported.forEach { imported ->
                        ensureActive()
                        lanStep = if (withAudio) "缓存 ${imported.pkg.title}"
                        else "更新字幕 ${imported.pkg.title}"
                        val cached = if (withAudio) {
                            AppGraph.prefetch.cacheNow(imported.pkg.id)
                        } else {
                            AppGraph.prefetch.cacheTextNow(imported.pkg.id)
                        }
                        if (cached < 0) {
                            bad += "${imported.pkg.title}：缓存任务被占用或失败"
                        }
                    }
                    lanBytes = 0L
                }
                val action = if (withAudio) "已导入并缓存" else "已导入并更新字幕"
                message = buildString {
                    if (ok.isNotEmpty()) append("$action：${ok.joinToString("、")}")
                    if (bad.isNotEmpty()) {
                        if (isNotEmpty()) append("\n")
                        append("失败：${bad.joinToString("；")}")
                    }
                }
            } catch (e: CancellationException) {
                message = "已停止" +
                    if (ok.isNotEmpty()) "（已完成 ${ok.size} 个：${ok.joinToString("、")}）" else ""
            } finally {
                lanStep = ""
                lanBytes = 0L
                busy = false
                lanJob = null
                refresh++
                // 正在播放的课也立刻换成新字幕，不用退出播放页。
                if (ok.isNotEmpty()) {
                    PlayerApi.act { svc -> svc.reloadSubtitles() }
                }
            }
        }
    }

    var autoChecked by remember { mutableStateOf(false) }
    // 加号进入：直接拉起本地文件选择器；同步进入：自动连 Hub 检查更新。
    LaunchedEffect(Unit) {
        if (intent == ImportIntent.Add) {
            autoChecked = true
            picker.launch(
                arrayOf("application/json", "application/zip", "application/octet-stream", "*/*")
            )
        } else if (!autoChecked && host.isNotBlank() && lanIndex == null) {
            autoChecked = true
            connectTo(listOf(host), port.toIntOrNull() ?: LAN_DEFAULT_PORT, quiet = true)
        }
    }

    val scroll = rememberScrollState()
    // 导入结果统一显示在头部下方；结果出来时自动回到顶部，避免用户找不到反馈
    LaunchedEffect(message) {
        if (message != null) scroll.animateScrollTo(0)
    }

    Column(
        Modifier
            .fillMaxSize()
            .verticalScroll(scroll)
            .padding(bottom = 28.dp)
    ) {
        PageHeader(
            title = "资源库",
            onBack = { nav.back() }
        )

        pendingOverwrite?.let { (courses, audio) ->
            AlertDialog(
                onDismissRequest = { pendingOverwrite = null },
                title = { Text("课程包已存在") },
                text = {
                    Text(
                        "有 ${courses.size} 门课已在本机：${courses.joinToString("、") { it.title }}。" +
                            "导入会覆盖同 id 的课程包；学习进度保留，变化的音频与字幕缓存需要重新下载。"
                    )
                },
                confirmButton = {
                    TextButton(onClick = {
                        pendingOverwrite = null
                        overwriteApproved = true
                        runLanImport(courses, audio)
                    }) { Text("确认覆盖") }
                },
                dismissButton = {
                    TextButton(onClick = { pendingOverwrite = null }) { Text("取消") }
                }
            )
        }

        message?.let { text ->
            val failed = text.contains("失败") || text.contains("连不上") || text.contains("错误")
            SoftCard(Modifier.padding(horizontal = 20.dp, vertical = 5.dp)) {
                Row(verticalAlignment = Alignment.CenterVertically) {
                    Text(
                        text,
                        fontSize = 12.sp,
                        color = if (failed) Color(0xFFC0392B) else Brand,
                        modifier = Modifier.weight(1f)
                    )
                    if (!failed && importedId != null) {
                        TextButton(onClick = {
                            val id = importedId
                            message = null
                            if (id != null) nav.goPlaylistDetail("course-$id")
                        }) { Text("打开教材", fontSize = 11.sp) }
                    }
                    TextButton(onClick = { message = null }) { Text("知道了", fontSize = 11.sp) }
                }
            }
        }

        // ---------- 已安装课程 ----------
        SectionLabel("已安装课程", "${entries.size} 个")
        entries.forEach { entry ->
            SoftCard(Modifier.padding(horizontal = 20.dp, vertical = 5.dp)) {
                Row(verticalAlignment = Alignment.CenterVertically) {
                    Column(Modifier.weight(1f)) {
                        Text(entry.title, fontSize = 15.sp, fontWeight = FontWeight.SemiBold)
                        Text(
                            "${entry.unitCount} 课" +
                                (if (entry.subtitleUnits > 0) " · 逐句 ${entry.subtitleUnits}" else " · 仅整课") +
                                " · " + (if (entry.builtIn) "内置" else entry.id),
                            fontSize = 11.sp,
                            color = InkMuted,
                            modifier = Modifier.padding(top = 3.dp)
                        )
                    }
                    if (!entry.builtIn) {
                        IconButton(onClick = { subtitleTarget = entry }, enabled = !busy) {
                            Icon(
                                Icons.Default.Refresh,
                                "更新字幕",
                                tint = InkMuted,
                                modifier = Modifier.size(19.dp)
                            )
                        }
                    }
                    IconButton(onClick = { pendingDelete = entry }) {
                        Icon(Icons.Default.Delete, "删除课程", tint = InkMuted, modifier = Modifier.size(19.dp))
                    }
                }
            }
        }

        Spacer(Modifier.height(14.dp))

        // ---------- 局域网 ----------
        SectionLabel("家里 WiFi 局域网导入", "电脑起一个服务即可")
        SoftCard(Modifier.padding(horizontal = 20.dp, vertical = 5.dp)) {
            Text("自动发现电脑上的资源站", fontSize = 13.sp, fontWeight = FontWeight.SemiBold)
            Text(
                "电脑上运行 python backend\\run.py 或 startSync.bat，手机与电脑连同一个 WiFi。",
                fontSize = 11.sp,
                color = InkMuted,
                modifier = Modifier.padding(top = 3.dp)
            )
            Spacer(Modifier.height(10.dp))
            Row(verticalAlignment = Alignment.CenterVertically) {
                OutlinedTextField(
                    value = host,
                    onValueChange = { host = it },
                    singleLine = true,
                    placeholder = { Text("langsync.local", fontSize = 12.sp) },
                    label = { Text("地址", fontSize = 11.sp) },
                    keyboardOptions = KeyboardOptions(keyboardType = KeyboardType.Uri),
                    modifier = Modifier.weight(1f)
                )
                Spacer(Modifier.width(8.dp))
                OutlinedTextField(
                    value = port,
                    onValueChange = { port = it.filter { c -> c.isDigit() }.take(5) },
                    singleLine = true,
                    label = { Text("端口", fontSize = 11.sp) },
                    keyboardOptions = KeyboardOptions(keyboardType = KeyboardType.Number),
                    modifier = Modifier.width(88.dp)
                )
            }
            Spacer(Modifier.height(8.dp))
            Row(verticalAlignment = Alignment.CenterVertically) {
                TextButton(
                    onClick = {
                        // 不在 WiFi 时别发广播：既扫不到，也白耗 2 秒电
                        if (!LanNet.isOnWifi(ctx)) {
                            message = "当前不在 WiFi，先连上家里的 WiFi 再扫描"
                            return@TextButton
                        }
                        scanning = true
                        scope.launch {
                            val list = AppGraph.lanDiscovery.scan()
                            found = list
                            scanning = false
                            when {
                                list.isEmpty() ->
                                    message = "没扫到服务：确认电脑上 backend/run.py 在跑、手机与电脑连的是同一个 WiFi"
                                list.size == 1 -> {
                                    val srv = list.first()
                                    message = "找到「${srv.name}」，正在连接…"
                                    connectTo(srv.candidates, srv.port, quiet = true)
                                }
                                else -> message = "扫到 ${list.size} 个服务，点一个连接"
                            }
                        }
                    },
                    enabled = !scanning && !lanLoading && !busy
                ) {
                    Icon(Icons.Default.Search, null, modifier = Modifier.size(16.dp))
                    Spacer(Modifier.width(4.dp))
                    Text("扫描局域网", fontSize = 12.sp)
                }
                if (scanning) {
                    Spacer(Modifier.width(8.dp))
                    CircularProgressIndicator(modifier = Modifier.size(15.dp), strokeWidth = 2.dp)
                    Spacer(Modifier.width(8.dp))
                    Text("正在广播查找…", fontSize = 11.sp, color = InkMuted)
                }
            }
            if (found.isNotEmpty()) {
                Spacer(Modifier.height(2.dp))
                found.forEach { srv ->
                    Row(
                        Modifier
                            .fillMaxWidth()
                            .clip(RoundedCornerShape(10.dp))
                            .clickable(enabled = !lanLoading && !busy) {
                                connectTo(srv.candidates, srv.port)
                            }
                            .padding(vertical = 8.dp, horizontal = 4.dp),
                        verticalAlignment = Alignment.CenterVertically
                    ) {
                        Icon(Icons.Default.Wifi, null, tint = Brand, modifier = Modifier.size(18.dp))
                        Spacer(Modifier.width(9.dp))
                        Column(Modifier.weight(1f)) {
                            Text(
                                srv.name,
                                fontSize = 13.sp,
                                fontWeight = FontWeight.Medium,
                                maxLines = 1
                            )
                            if (srv.detail.isNotBlank()) {
                                Text(
                                    srv.detail,
                                    fontSize = 10.sp,
                                    color = InkMuted,
                                    maxLines = 1,
                                    overflow = TextOverflow.Ellipsis
                                )
                            }
                        }
                        Text(":${srv.port}", fontSize = 11.sp, color = InkMuted)
                    }
                }
            }
            Spacer(Modifier.height(8.dp))
            Row(verticalAlignment = Alignment.CenterVertically) {
                Button(
                    onClick = {
                        val p = port.toIntOrNull() ?: LAN_DEFAULT_PORT
                        connectTo(listOf(host), p)
                    },
                    enabled = host.isNotBlank() && !lanLoading && !busy,
                    shape = RoundedCornerShape(999.dp)
                ) {
                    Icon(Icons.Default.Wifi, null, modifier = Modifier.size(16.dp))
                    Spacer(Modifier.width(4.dp))
                    Text(if (lanIndex == null) "连接" else "检查更新", fontSize = 12.sp)
                }
                if (lanLoading) {
                    Spacer(Modifier.width(12.dp))
                    CircularProgressIndicator(modifier = Modifier.size(18.dp), strokeWidth = 2.dp)
                }
                Spacer(Modifier.weight(1f))
                if (lanIndex != null) {
                    TextButton(onClick = { lanIndex = null; selectedLan = emptySet() }) {
                        Text("断开", fontSize = 11.sp)
                    }
                }
            }
            Spacer(Modifier.height(10.dp))
            Row(verticalAlignment = Alignment.CenterVertically) {
                Column(Modifier.weight(1f)) {
                    Text("同时缓存音频", fontSize = 12.sp, fontWeight = FontWeight.Medium)
                }
                Switch(
                    checked = cacheAudio,
                    onCheckedChange = { cacheAudio = it },
                    enabled = !busy
                )
            }
        }

        val index = lanIndex
        if (index != null) {
            val installedMap = entries.associateBy { it.id }
            val updates = index.courses.filter { c ->
                val e = installedMap[c.id]
                e != null && c.rev.isNotBlank() && e.remoteRev != c.rev
            }
            Spacer(Modifier.height(8.dp))
            SoftCard(Modifier.padding(horizontal = 20.dp, vertical = 5.dp)) {
                Row(verticalAlignment = Alignment.CenterVertically) {
                    Column(Modifier.weight(1f)) {
                        Text(index.name, fontSize = 14.sp, fontWeight = FontWeight.SemiBold)
                        Text(
                            "${index.courses.size} 个课程包 · 选中 ${selectedLan.size}" +
                                if (updates.isNotEmpty()) " · ${updates.size} 个有更新" else " · 已是最新",
                            fontSize = 11.sp,
                            color = if (updates.isNotEmpty()) Brand else InkMuted
                        )
                    }
                    if (updates.isNotEmpty()) {
                        Button(
                            onClick = { runLanImport(updates, cacheAudio) },
                            enabled = !busy,
                            shape = RoundedCornerShape(999.dp),
                            contentPadding = PaddingValues(horizontal = 12.dp, vertical = 6.dp)
                        ) {
                            Text(
                                if (cacheAudio) "更新 ${updates.size} 个"
                                else "更新文本 ${updates.size} 个",
                                fontSize = 11.sp
                            )
                        }
                    }
                    IconButton(onClick = {
                        selectedLan = if (selectedLan.size == index.courses.size) emptySet()
                        else index.courses.map { it.key }.toSet()
                    }) {
                        Icon(
                            if (selectedLan.size == index.courses.size) Icons.Default.CheckCircle
                            else Icons.Default.RadioButtonUnchecked,
                            "全选",
                            tint = if (selectedLan.size == index.courses.size) Brand else InkMuted,
                            modifier = Modifier.size(20.dp)
                        )
                    }
                }
                Spacer(Modifier.height(6.dp))
                index.courses.forEach { course ->
                    val checked = course.key in selectedLan
                    val installedEntry = installedMap[course.id]
                    val installed = installedEntry != null
                    val update = installedEntry != null &&
                        course.rev.isNotBlank() && installedEntry.remoteRev != course.rev
                    Row(
                        Modifier
                            .fillMaxWidth()
                            .clickable {
                                selectedLan = if (checked) selectedLan - course.key else selectedLan + course.key
                            }
                            .padding(vertical = 7.dp),
                        verticalAlignment = Alignment.CenterVertically
                    ) {
                        Icon(
                            if (checked) Icons.Default.CheckCircle else Icons.Default.RadioButtonUnchecked,
                            null,
                            tint = if (checked) Brand else Color(0xFFC7CBD8),
                            modifier = Modifier.size(19.dp)
                        )
                        Spacer(Modifier.width(9.dp))
                        Column(Modifier.weight(1f)) {
                            Text(
                                course.title,
                                fontSize = 13.sp,
                                fontWeight = FontWeight.Medium,
                                maxLines = 1
                            )
                            Text(
                                buildString {
                                    if (course.units > 0) append("${course.units} 课")
                                    if (course.subtitleUnits > 0) append(" · 逐句 ${course.subtitleUnits}")
                                    if (course.sizeText().isNotBlank()) append(" · ${course.sizeText()}")
                                    append(
                                        when {
                                            course.isZip -> " · 整包"
                                            course.isCatalog -> " · 直连"
                                            else -> " · 外链"
                                        }
                                    )
                                    if (course.mediaKind == "video") append(" · 视频")
                                    else if (course.mediaKind == "mixed") append(" · 音视频")
                                    if (update) append(" · 有更新")
                                    else if (installed) append(" · 已安装")
                                },
                                fontSize = 10.sp,
                                color = InkMuted
                            )
                        }
                        IconButton(
                            // “重新缓存”明确要音频；更新/新导入跟随顶部开关。
                            onClick = {
                                runLanImport(
                                    listOf(course),
                                    if (installed && !update) true else cacheAudio
                                )
                            },
                            enabled = !busy
                        ) {
                            Icon(
                                if (installed) Icons.Default.Refresh else Icons.Default.Download,
                                when {
                                    update && cacheAudio -> "更新并缓存"
                                    update -> "只更新文本"
                                    installed -> "重新缓存"
                                    cacheAudio -> "导入并缓存"
                                    else -> "只导入文本"
                                },
                                tint = if (busy) InkMuted else Brand,
                                modifier = Modifier.size(20.dp)
                            )
                        }
                    }
                }
                Spacer(Modifier.height(8.dp))
                Button(
                    onClick = {
                        runLanImport(
                            index.courses.filter { it.key in selectedLan },
                            cacheAudio
                        )
                    },
                    enabled = !busy && selectedLan.isNotEmpty(),
                    modifier = Modifier.fillMaxWidth()
                ) {
                    Text(
                        "导入所选 ${selectedLan.size} 个" + if (cacheAudio) "并缓存" else "",
                        fontSize = 13.sp
                    )
                }
            }
        }

        // ---------- 进度 ----------
        if (busy) {
            Spacer(Modifier.height(10.dp))
            SoftCard(Modifier.padding(horizontal = 20.dp, vertical = 5.dp)) {
                Row(verticalAlignment = Alignment.CenterVertically) {
                    CircularProgressIndicator(modifier = Modifier.size(18.dp), strokeWidth = 2.dp)
                    Spacer(Modifier.width(10.dp))
                    Column(Modifier.weight(1f)) {
                        Text(lanStep.ifBlank { "正在处理…" }, fontSize = 12.sp, fontWeight = FontWeight.Medium)
                        if (lanBytes > 0) {
                            Text("已下载 ${formatSize(lanBytes)}", fontSize = 10.sp, color = InkMuted)
                        }
                    }
                    if (lanJob != null) {
                        TextButton(onClick = {
                            lanStep = "正在停止…"
                            lanJob?.cancel()
                        }) {
                            Text("停止", fontSize = 11.sp)
                        }
                    }
                }
            }
        }
        prefetchJob?.takeIf { it.running }?.let { job ->
            Spacer(Modifier.height(10.dp))
            SoftCard(Modifier.padding(horizontal = 20.dp, vertical = 5.dp)) {
                Text(
                    if (job.textOnly) "正在更新字幕「${job.title}」"
                    else "正在缓存「${job.title}」",
                    fontSize = 12.sp,
                    fontWeight = FontWeight.Medium
                )
                Text(
                    "${job.done}/${job.total} · ${job.currentLabel}" + if (job.failed > 0) " · 失败 ${job.failed}" else "",
                    fontSize = 10.sp,
                    color = InkMuted,
                    modifier = Modifier.padding(top = 2.dp)
                )
                Spacer(Modifier.height(8.dp))
                LinearProgressIndicator(
                    progress = { job.fraction },
                    color = Brand,
                    trackColor = Color(0xFFECEEF5),
                    modifier = Modifier.fillMaxWidth().height(4.dp)
                )
                Spacer(Modifier.height(6.dp))
                TextButton(onClick = {
                    // cacheNow 跑在批量任务里，必须连 lanJob 一起取消，否则会继续下一门课。
                    lanStep = "正在停止…"
                    lanJob?.cancel()
                    AppGraph.prefetch.cancel()
                }) { Text("停止", fontSize = 11.sp) }
            }
        }

        Spacer(Modifier.height(16.dp))

        // ---------- 本地文件 ----------
        SectionLabel("本地导入")
        SoftCard(Modifier.padding(horizontal = 20.dp, vertical = 5.dp)) {
            Text("一次可以选多个文件", fontSize = 13.sp, fontWeight = FontWeight.SemiBold)
            Text(
                "支持 .zip / .json",
                fontSize = 11.sp,
                color = InkMuted,
                modifier = Modifier.padding(top = 3.dp, bottom = 10.dp)
            )
            Button(
                onClick = {
                    picker.launch(
                        arrayOf("application/json", "application/zip", "application/octet-stream", "*/*")
                    )
                },
                enabled = !busy,
                modifier = Modifier.fillMaxWidth()
            ) { Text("选择本地文件（可多选）") }
        }

        Spacer(Modifier.height(10.dp))
        SoftCard(Modifier.padding(horizontal = 20.dp, vertical = 5.dp)) {
            Text("从链接导入", fontSize = 13.sp, fontWeight = FontWeight.SemiBold)
            Text(
                "填 course.json 的地址，音频/字幕用绝对外链或包内相对路径。",
                fontSize = 11.sp,
                color = InkMuted,
                modifier = Modifier.padding(top = 3.dp)
            )
            Spacer(Modifier.height(8.dp))
            OutlinedTextField(
                value = url,
                onValueChange = { url = it },
                singleLine = true,
                placeholder = { Text("https://…/course.json", fontSize = 12.sp) },
                modifier = Modifier.fillMaxWidth()
            )
            Row(
                verticalAlignment = Alignment.CenterVertically,
                horizontalArrangement = Arrangement.spacedBy(2.dp)
            ) {
                listOf(2 to "第二册", 3 to "第三册", 4 to "第四册").forEach { (vol, label) ->
                    TextButton(
                        onClick = { url = sampleCourseUrl(vol) },
                        enabled = !busy
                    ) { Text(label, fontSize = 11.sp) }
                }
            }
            Spacer(Modifier.height(4.dp))
            Button(
                onClick = {
                    busy = true
                    scope.launch {
                        val result = AppGraph.registry.importUrl(url.trim())
                        message = result.fold(
                            onSuccess = { "已从链接导入「${it.title}」${it.units.size} 课" },
                            onFailure = { "链接导入失败：${it.message}" }
                        )
                        refresh++
                        busy = false
                    }
                },
                enabled = !busy && url.isNotBlank(),
                modifier = Modifier.fillMaxWidth()
            ) { Text("从链接导入") }
        }


    }

    subtitleTarget?.let { target ->
        AlertDialog(
            onDismissRequest = { subtitleTarget = null },
            title = { Text("更新字幕") },
            text = {
                Text(
                    "只替换「${target.title}」的字幕文件，不动音频、课程结构与学习进度。\n\n" +
                        "· 从原链接重新下载：适合外链课程，服务器上的 LRC 已更新。\n" +
                        "· 选择课程包 zip"
                )
            },
            confirmButton = {
                TextButton(
                    onClick = {
                        subtitleTarget = null
                        busy = true
                        scope.launch {
                            val result = AppGraph.registry.refreshSubtitles(target.id)
                            message = result.fold(
                                onSuccess = { u ->
                                    "已重新下载「${u.courseTitle}」${u.units} 课字幕（${u.files} 个）" +
                                        if (u.skipped > 0) "，跳过 ${u.skipped} 条本地/空字幕" else ""
                                },
                                onFailure = { "字幕更新失败：${it.message}" }
                            )
                            busy = false
                            if (result.isSuccess) PlayerApi.act { svc -> svc.reloadSubtitles() }
                        }
                    },
                    enabled = !busy
                ) { Text("从原链接重新下载", fontSize = 12.sp) }
            },
            dismissButton = {
                Row {
                    TextButton(
                        onClick = {
                            zipTarget = target
                            subtitleTarget = null
                            zipPicker.launch(
                                arrayOf("application/zip", "application/octet-stream", "*/*")
                            )
                        },
                        enabled = !busy
                    ) { Text("选择课程包 zip", fontSize = 12.sp) }
                    TextButton(onClick = { subtitleTarget = null }) {
                        Text("取消", fontSize = 12.sp)
                    }
                }
            }
        )
    }

    pendingDelete?.let { target ->
        AlertDialog(
            onDismissRequest = { pendingDelete = null },
            title = { Text(if (target.builtIn) "移除内置课程" else "删除课程包") },
            text = {
                Text(
                    if (target.builtIn) {
                        "「${target.title}」是应用自带的课程，移除后不会再出现在课程列表里，" +
                            "也不占存储空间。收藏、播单与计划中引用它的条目会一并清理。"
                    } else {
                        "「${target.title}」及其已缓存的音频、字幕会一起删掉。" +
                            "收藏、播单与计划中引用它的条目会一并清理。"
                    }
                )
            },
            confirmButton = {
                TextButton(onClick = {
                    val playing = PlaybackBus.state.value.courseId
                    AppGraph.registry.remove(target.id)
                    if (playing == target.id) PlayerApi.act { svc -> svc.stopPlayback() }
                    message = "已删除「${target.title}」"
                    pendingDelete = null
                    refresh++
                }) { Text("删除") }
            },
            dismissButton = {
                TextButton(onClick = { pendingDelete = null }) { Text("取消") }
            }
        )
    }
}

/**
 * 演示用的公网课程包（langstu 规范，运行时按需拉取，不随 APK 打包）。
 * 早期版本内置第一册，现已移除；示例从第二册起。
 * 用 fastly 镜像：cdn.jsdelivr.net 与 raw.githubusercontent 在国内经常不通。
 */
/** 与 backend/run.py 的默认端口保持一致。 */
private const val LAN_DEFAULT_PORT = 31366

private fun sampleCourseUrl(volume: Int) =
    "https://fastly.jsdelivr.net/gh/aikawarazu/langstu@data-v1.1.0/data/courses/nce$volume.json"

private fun formatReport(report: ImportReport): String = buildString {
    if (report.imported.isNotEmpty()) {
        append("已导入 ")
        append(report.imported.joinToString("、") { "${it.pkg.title}（${it.pkg.units.size} 课）" })
    }
    if (report.errors.isNotEmpty()) {
        if (isNotEmpty()) append("\n")
        append("跳过：${report.errors.joinToString("；")}")
    }
}

private fun formatSize(bytes: Long): String = when {
    bytes < 1024 -> "$bytes B"
    bytes < 1024 * 1024 -> "%.0f KB".format(bytes / 1024f)
    else -> "%.1f MB".format(bytes / 1024f / 1024f)
}

/** 只观察 prefetch job 的轻量封装，避免在每个页面重复写 collectAsState。 */
