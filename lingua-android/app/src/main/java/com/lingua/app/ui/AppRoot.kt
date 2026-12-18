package com.lingua.app.ui

import androidx.activity.compose.BackHandler
import androidx.compose.animation.AnimatedContent
import androidx.compose.animation.EnterTransition
import androidx.compose.animation.ExitTransition
import androidx.compose.animation.core.tween
import androidx.compose.animation.fadeIn
import androidx.compose.animation.fadeOut
import androidx.compose.animation.scaleIn
import androidx.compose.animation.slideInHorizontally
import androidx.compose.animation.slideInVertically
import androidx.compose.animation.slideOutHorizontally
import androidx.compose.animation.slideOutVertically
import androidx.compose.animation.togetherWith
import androidx.compose.foundation.background
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.ColumnScope
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.RowScope
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.WindowInsets
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.offset
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.systemBars
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.layout.windowInsetsPadding
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.automirrored.filled.ArrowBack
import androidx.compose.material.icons.automirrored.filled.List
import androidx.compose.material.icons.automirrored.filled.QueueMusic
import androidx.compose.material.icons.filled.EventRepeat
import androidx.compose.material.icons.filled.Home
import androidx.compose.material.icons.filled.Person
import androidx.compose.material3.Card
import androidx.compose.material3.CardDefaults
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.NavigationBar
import androidx.compose.material3.NavigationBarItem
import androidx.compose.material3.NavigationBarItemDefaults
import androidx.compose.material3.Scaffold
import androidx.compose.material3.SnackbarHost
import androidx.compose.material3.SnackbarHostState
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.collectAsState
import androidx.compose.runtime.getValue
import androidx.compose.runtime.key
import androidx.compose.runtime.mutableStateListOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.draw.clipToBounds
import androidx.compose.ui.draw.shadow
import androidx.compose.ui.geometry.Offset
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.graphicsLayer
import androidx.compose.ui.graphics.lerp
import androidx.compose.ui.graphics.vector.ImageVector
import androidx.compose.ui.layout.layout
import androidx.compose.ui.layout.onGloballyPositioned
import androidx.compose.ui.layout.onSizeChanged
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.platform.LocalDensity
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.Constraints
import androidx.compose.ui.unit.IntOffset
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import com.lingua.app.data.course.CourseHolder
import com.lingua.app.data.net.FeedbackApi
import com.lingua.app.data.net.ProgressSync
import com.lingua.app.data.store.AppGraph
import com.lingua.app.data.store.Plan
import com.lingua.app.data.store.Playlist
import com.lingua.app.data.store.Settings
import com.lingua.app.data.store.StoreState
import com.lingua.app.player.PlayState
import com.lingua.app.player.PlaybackBus
import com.lingua.app.player.PlayerApi
import com.lingua.app.ui.components.AutoUpdatePrompt
import com.lingua.app.ui.components.MiniPlayer
import com.lingua.app.ui.components.PrivacyEffects
import com.lingua.app.ui.screens.HomeScreen
import com.lingua.app.ui.screens.ImportScreen
import com.lingua.app.ui.screens.IntensiveScreen
import com.lingua.app.ui.screens.LibraryScreen
import com.lingua.app.ui.screens.PlanScreen
import com.lingua.app.ui.screens.PlayerScreen
import com.lingua.app.ui.screens.PlaylistScreen
import com.lingua.app.ui.screens.ProfileScreen
import com.lingua.app.ui.screens.SettingsScreen
import com.lingua.app.ui.screens.CacheScreen
import com.lingua.app.ui.screens.StorageScreen
import com.lingua.app.ui.screens.AboutScreen
import com.lingua.app.ui.screens.FeedbackEditScreen
import com.lingua.app.ui.screens.FeedbackScreen
import com.lingua.app.ui.screens.PlaylistDetailScreen
import com.lingua.app.ui.theme.Brand
import com.lingua.app.ui.theme.InkMuted
import com.lingua.app.ui.theme.InkPrimary
import com.lingua.app.ui.theme.PageBg
import com.lingua.app.ui.theme.PlayerBg
import kotlinx.coroutines.delay
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlin.math.roundToInt

enum class Screen {
    Home, Library, Plan, Playlist, PlaylistDetail, Profile,
    Settings, Player, Intensive, Cache, Storage, About, Import,
    Feedback, FeedbackEdit
}

/** 进入资源库时的落点：加号=直接导入，同步=检查更新。 */
enum class ImportIntent { Add, Update }

/** 页面层级：tab 之间淡入淡出，二级页左右推拉，播放页从底部升起 / 落回。 */
enum class NavAnim { Tab, Push, Pop, Player, PlayerClose }

/**
 * 真·返回栈。之前只存一层 previous，导致
 * 「播放页 → 设置 → 返回播放页 → 再返回」原地不动（previous 被自己覆盖）。
 */
class NavState {
    private val stack = mutableStateListOf(Screen.Home)
    var importIntent by mutableStateOf(ImportIntent.Update)
        private set
    var playlistId by mutableStateOf<String?>(null)
        private set
    var feedbackId by mutableStateOf<String?>(null)
        private set
    var anim by mutableStateOf(NavAnim.Tab)
        private set

    val screen: Screen get() = stack.last()
    val previous: Screen get() = stack.getOrElse(stack.size - 2) { stack.last() }
    val canGoBack: Boolean get() = stack.size > 1

    /** 播放页是盖在最上面的抽屉，底下要渲染的是栈里最近一个非播放页。 */
    val contentScreen: Screen
        get() = stack.lastOrNull { it != Screen.Player && it != Screen.Intensive } ?: Screen.Home

    /**
     * @param asRoot 底部 Tab 点击：直接回到该 Tab 的根；否则压栈（保留返回路径）。
     */
    fun go(s: Screen, asRoot: Boolean = false) {
        // 普通入口默认按“检查更新”进入资源库，避免沿用上次的加号意图。
        if (s == Screen.Import) importIntent = ImportIntent.Update
        push(s, asRoot)
    }

    fun openPlayer() = go(Screen.Player)

    fun goImport(intent: ImportIntent) {
        importIntent = intent
        push(Screen.Import, asRoot = false)
    }

    fun goPlaylistDetail(id: String) {
        playlistId = id
        push(Screen.PlaylistDetail, asRoot = false)
    }

    fun goFeedbackEdit(id: String?) {
        feedbackId = id
        push(Screen.FeedbackEdit, asRoot = false)
    }

    private fun push(s: Screen, asRoot: Boolean) {
        if (s == stack.last()) {
            if (asRoot && stack.size > 1) {
                stack.clear()
                stack.add(s)
                anim = NavAnim.Tab
            }
            return
        }
        anim = when {
            asRoot -> NavAnim.Tab
            s == Screen.Player || s == Screen.Intensive -> NavAnim.Player
            else -> NavAnim.Push
        }
        if (asRoot) {
            stack.clear()
            stack.add(s)
        } else {
            stack.add(s)
        }
    }

    /** @return 是否真的退了一层；false 表示已在根页面（交给系统退出）。 */
    fun back(): Boolean {
        if (stack.size <= 1) return false
        val from = stack.last()
        stack.removeAt(stack.lastIndex)
        anim = if (from == Screen.Player || from == Screen.Intensive) {
            NavAnim.PlayerClose
        } else {
            NavAnim.Pop
        }
        return true
    }
}

/** 全局轻提示：任何页面 post 一句，由顶层 Snackbar 统一展示。 */
object UiToast {
    private val _text = MutableStateFlow<String?>(null)
    val text: StateFlow<String?> = _text

    fun show(message: String) {
        _text.value = message
    }

    fun clear() {
        _text.value = null
    }
}

/**
 * 二级页归属到某个 Tab：进设置时「我的」保持高亮，
 * 用户始终知道自己在哪一层，而不是底部一排全灰。
 */
private fun Screen.rootTab(): Screen = when (this) {
    Screen.Settings, Screen.Cache, Screen.Storage, Screen.About,
    Screen.Feedback, Screen.FeedbackEdit -> Screen.Profile
    Screen.Library, Screen.Import, Screen.PlaylistDetail -> Screen.Playlist
    else -> this
}

data class Tab(val screen: Screen, val label: String, val icon: ImageVector)

private val TABS = listOf(
    Tab(Screen.Home, "今日", Icons.Default.Home),
    Tab(Screen.Playlist, "播单", Icons.AutoMirrored.Filled.QueueMusic),
    Tab(Screen.Plan, "计划", Icons.Default.EventRepeat),
    Tab(Screen.Profile, "我的", Icons.Default.Person)
)

@Composable
fun LinguaApp() {
    val nav = remember { NavState() }
    val play by PlaybackBus.state.collectAsState()
    val store by AppGraph.store.state.collectAsState()
    val revision by CourseHolder.revision.collectAsState()
    val snackbar = remember { SnackbarHostState() }
    val toast by UiToast.text.collectAsState()
    val scope = rememberCoroutineScope()
    val sheet = remember { PlayerSheet(scope) }
    val playerOpen = nav.screen == Screen.Player || nav.screen == Screen.Intensive
    var barHeight by remember { mutableStateOf(0) }

    // 冷启动还没起播：播放条用「上次听到的那一课」占位，课程包找不到就不显示
    val idleUnit = remember(store.lastCourseId, store.lastUnitId, revision) {
        val cid = store.lastCourseId ?: store.settings.activeCourseId
        store.lastUnitId?.let { uid ->
            AppGraph.registry.get(cid)?.units?.firstOrNull { it.id == uid }
        }
    }

    // 播放页进出都走抽屉：打开时升满，退出时先落回迷你条再出栈
    LaunchedEffect(playerOpen) { sheet.settle(playerOpen) }

    PrivacyEffects(store)

    // 学习进度：进前台同步一次，之后每 5 分钟补一次（内部还有 1 分钟节流）
    val ctx = LocalContext.current
    LaunchedEffect(Unit) {
        suspend fun syncFeedback() {
            val settings = AppGraph.store.state.value.settings
            val host = settings.lanHost
            val port = settings.lanPort
            FeedbackApi.list(ctx, host, port, 0L).getOrNull()?.let { remote ->
                remote.forEach { r ->
                    val local = AppGraph.store.state.value.feedbacks.firstOrNull { it.id == r.id }
                    if (local != null && r.updatedAt >= local.updatedAt) {
                        AppGraph.store.saveFeedback(
                            local.copy(status = r.status, reply = r.reply, updatedAt = r.updatedAt)
                        )
                    }
                }
            }
            AppGraph.store.state.value.feedbacks
                .filter { it.status == "pending" }
                .forEach { f ->
                    FeedbackApi.submit(ctx, host, port, f, "ForegroundSync").getOrNull()?.let { done ->
                        AppGraph.store.saveFeedback(done.copy(status = "sent"))
                    }
                }
        }
        AppGraph.store.ensureTodayPlan()
        ProgressSync.refreshStatus(ctx)
        ProgressSync.autoSync(ctx)
        // 同步可能改写计划参数，参数变更后快照已作废，这里补一次生成。
        AppGraph.store.ensureTodayPlan()
        syncFeedback()
        while (true) {
            delay(5 * 60_000L)
            ProgressSync.autoSync(ctx)
            syncFeedback()
        }
    }

    LaunchedEffect(play.error) {
        val message = play.error
        if (message != null) {
            snackbar.showSnackbar(message)
            PlayerApi.act { it.clearError() }
        }
    }

    LaunchedEffect(toast) {
        val t = toast
        if (t != null) {
            snackbar.showSnackbar(t)
            UiToast.clear()
        }
    }

    BackHandler(enabled = nav.canGoBack) {
        if (playerOpen) sheet.settle(false) { nav.back() } else nav.back()
    }

    Box(
        Modifier
            .fillMaxSize()
            .onGloballyPositioned {
                sheet.rootYPx = it.localToWindow(Offset.Zero).y
                sheet.heightPx = it.size.height.toFloat()
            }
    ) {
        Scaffold(
            containerColor = PageBg,
            bottomBar = {
                Column(Modifier.onSizeChanged { barHeight = it.height }) {
                    if (play.unitId.isNotBlank() || idleUnit != null) {
                        MiniPlayer(nav, play, store, sheet)
                    }
                    NavigationBar(
                        containerColor = Color.White,
                        tonalElevation = 0.dp
                    ) {
                        val root = nav.screen.rootTab()
                        TABS.forEach { tab ->
                            NavigationBarItem(
                                selected = root == tab.screen,
                                onClick = { nav.go(tab.screen, asRoot = true) },
                                icon = { Icon(tab.icon, contentDescription = tab.label) },
                                label = { Text(tab.label, fontSize = 11.sp) },
                                alwaysShowLabel = true,
                                colors = NavigationBarItemDefaults.colors(
                                    selectedIconColor = Brand,
                                    selectedTextColor = Brand,
                                    indicatorColor = Color(0xFFEDEEFC),
                                    unselectedIconColor = InkMuted,
                                    unselectedTextColor = InkMuted
                                )
                            )
                        }
                    }
                }
            }
        ) { padding ->
            Box(
                Modifier
                    .padding(padding)
                    .fillMaxSize()
            ) {
                AnimatedContent(
                    targetState = nav.contentScreen,
                    transitionSpec = {
                        when (nav.anim) {
                            NavAnim.Tab -> (fadeIn(tween(220)) + scaleIn(tween(220), initialScale = 0.97f))
                                .togetherWith(fadeOut(tween(140)))
                            NavAnim.Push -> slideInHorizontally(tween(280)) { it }
                                .togetherWith(slideOutHorizontally(tween(280)) { -it / 4 })
                            NavAnim.Pop -> EnterTransition.None
                                .togetherWith(slideOutHorizontally(tween(280)) { it })
                            // 播放页自己是抽屉，进出都不走这里
                            NavAnim.Player, NavAnim.PlayerClose -> EnterTransition.None
                                .togetherWith(ExitTransition.None)
                        }
                    },
                    label = "screen"
                ) { screen ->
                    // 导入页不随课程切换重建，避免导入结果提示被清掉
                    if (screen == Screen.Import) {
                        ImportScreen(nav, store, nav.importIntent)
                    } else {
                        key(revision) {
                            when (screen) {
                                Screen.Home -> HomeScreen(nav, store, play)
                                Screen.Library -> LibraryScreen(nav, store)
                                Screen.Plan -> PlanScreen(nav, store)
                                Screen.Playlist -> PlaylistScreen(nav, store, play)
                                Screen.PlaylistDetail -> PlaylistDetailScreen(
                                    nav, store, play, nav.playlistId.orEmpty()
                                )
                                Screen.Feedback -> FeedbackScreen(nav, store)
                                Screen.FeedbackEdit -> FeedbackEditScreen(nav, store, nav.feedbackId)
                                Screen.Profile -> ProfileScreen(nav, store)
                                Screen.Settings -> SettingsScreen(nav, store)
                                Screen.Cache -> CacheScreen(nav)
                                Screen.Storage -> StorageScreen(nav)
                                Screen.About -> AboutScreen(nav)
                                Screen.Player, Screen.Intensive, Screen.Import -> Unit
                            }
                        }
                    }
                }
            }
        }

        // 播放页：迷你条原地长成整页（容器变换），不是另起一层盖上来。
        // 上边从迷你条顶边升到屏幕顶、下边压过底部 tab；底色由白转深，内容跟着淡入。
        if (playerOpen || sheet.dragging || sheet.progress > 0f) {
            val p = sheet.progress
            val fullH = sheet.heightPx
            val hasBar = sheet.barBottomPx > 0f
            val top = if (hasBar) sheet.barTopPx * (1f - p) else fullH * (1f - p)
            val bottom = if (hasBar) {
                sheet.barBottomPx + (fullH - sheet.barBottomPx) * p
            } else {
                fullH
            }
            val rectH = (bottom - top).coerceAtLeast(0f)
            val density = LocalDensity.current
            Box(
                Modifier
                    .offset { IntOffset(0, top.roundToInt()) }
                    .fillMaxWidth()
                    .height(with(density) { rectH.toDp() })
                    .shadow(8.dp)
                    .clipToBounds()
                    .graphicsLayer { alpha = (p / 0.12f).coerceAtMost(1f) }
                    .background(lerp(Color.White, PlayerBg, (p / 0.2f).coerceAtMost(1f)))
            ) {
                // 内容始终按整屏排版，底边贴着这条矩形的底边，露出来的部分就是播放页下半截
                Box(
                    Modifier
                        .layout { measurable, constraints ->
                            val h = fullH.roundToInt().coerceAtLeast(1)
                            val placeable = measurable.measure(Constraints.fixed(constraints.maxWidth, h))
                            layout(constraints.maxWidth, constraints.maxHeight) {
                                placeable.place(0, constraints.maxHeight - h)
                            }
                        }
                        .windowInsetsPadding(WindowInsets.systemBars)
                        .graphicsLayer { alpha = ((p - 0.08f) / 0.5f).coerceIn(0f, 1f) }
                ) {
                    if (nav.screen == Screen.Intensive) {
                        IntensiveScreen(nav, store, play, sheet)
                    } else {
                        PlayerScreen(nav, store, play, sheet)
                    }
                }
            }
        }

        // 轻提示要盖在播放页上面，所以放在最外层，按底栏高度让位
        SnackbarHost(
            snackbar,
            modifier = Modifier
                .align(Alignment.BottomCenter)
                .padding(bottom = with(LocalDensity.current) { barHeight.toDp() })
        )
    }

    AutoUpdatePrompt(store.settings.lanHost, store.settings.lanPort)
}

@Composable
fun PageHeader(
    title: String,
    subtitle: String? = null,
    onBack: (() -> Unit)? = null,
    actions: @Composable RowScope.() -> Unit = {}
) {
    Row(
        Modifier
            .fillMaxWidth()
            .padding(start = if (onBack != null) 8.dp else 20.dp, end = 20.dp, top = 18.dp, bottom = 18.dp),
        verticalAlignment = Alignment.CenterVertically,
        horizontalArrangement = Arrangement.SpaceBetween
    ) {
        if (onBack != null) {
            IconButton(onClick = onBack) {
                Icon(
                    Icons.AutoMirrored.Filled.ArrowBack,
                    "返回",
                    tint = MaterialTheme.colorScheme.onSurface
                )
            }
            Spacer(Modifier.width(2.dp))
        }
        Column(Modifier.weight(1f)) {
            Text(
                title,
                fontSize = 24.sp,
                fontWeight = FontWeight.Bold,
                color = MaterialTheme.colorScheme.onSurface,
                maxLines = 1,
                overflow = TextOverflow.Ellipsis
            )
            if (subtitle != null) {
                Text(
                    subtitle,
                    fontSize = 12.sp,
                    color = InkMuted,
                    maxLines = 1,
                    overflow = TextOverflow.Ellipsis,
                    modifier = Modifier.padding(top = 3.dp)
                )
            }
        }
        Row(verticalAlignment = Alignment.CenterVertically) { actions() }
    }
}

@Composable
fun SoftCard(
    modifier: Modifier = Modifier,
    onClick: (() -> Unit)? = null,
    content: @Composable ColumnScope.() -> Unit
) {
    val shape = RoundedCornerShape(20.dp)
    val m = modifier
        .fillMaxWidth()
        .clip(shape)
        .let { base -> if (onClick != null) base.clickable(onClick = onClick) else base }
    Card(
        modifier = m,
        shape = shape,
        colors = CardDefaults.cardColors(containerColor = Color.White),
        elevation = CardDefaults.cardElevation(defaultElevation = 1.dp)
    ) {
        Column(Modifier.padding(18.dp), content = content)
    }
}

@Composable
fun SmallPill(text: String, active: Boolean = false) {
    Card(
        shape = RoundedCornerShape(999.dp),
        colors = CardDefaults.cardColors(
            containerColor = if (active) Brand else Color(0xFFF1F2F8)
        )
    ) {
        Text(
            text,
            fontSize = 11.sp,
            fontWeight = if (active) FontWeight.SemiBold else FontWeight.Normal,
            color = if (active) Color.White else InkMuted,
            modifier = Modifier.padding(horizontal = 12.dp, vertical = 6.dp)
        )
    }
}

@Composable
fun SectionLabel(text: String, trailing: String? = null) {
    Row(
        Modifier.fillMaxWidth().padding(horizontal = 20.dp, vertical = 8.dp),
        horizontalArrangement = Arrangement.SpaceBetween,
        verticalAlignment = Alignment.CenterVertically
    ) {
        Text(text, fontSize = 13.sp, fontWeight = FontWeight.SemiBold, color = InkPrimary)
        if (trailing != null) Text(trailing, fontSize = 11.sp, color = InkMuted)
    }
}
