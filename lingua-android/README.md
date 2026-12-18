# EarLoop Android

Kotlin + Jetpack Compose + Media3。单 Activity、Compose 手写导航，无第三方 DI / 路由框架。

## 构建

```powershell
$env:JAVA_HOME='C:\Program Files\Java\jdk-17'
..\.toolchain\gradle\gradle-8.9\bin\gradle.bat :app:assembleDebug
```

APK：`app/build/outputs/apk/debug/app-debug.apk`

`local.properties` 里的 `sdk.dir` 指向仓库根的 `.toolchain/android-sdk`。

## 源码结构

```
com.lingua.app
├── LinguaApp.kt              应用入口：初始化 Store、播放服务、通知渠道
├── MainActivity.kt           单 Activity，setContent { AppRoot() }，FLAG_SECURE 开关
│
├── data/
│   ├── store/                本机状态与资源定位
│   │   ├── Store.kt          StoreState（设置/收藏/播单/每日时长/完成记录/计划）+ JSON 持久化
│   │   ├── UnitAliases.kt    单元别名迁移：课程改版后把旧 unit id 映射到新 id，保住进度
│   │   ├── StorageScanner.kt 本机存储占用扫描
│   │   ├── AppGraph.kt       全局单例：store + course holder + 播放器代理
│   │   └── Cache.kt          课程包与音频的本地缓存、清理
│   ├── course/               课程包模型与解析
│   │   ├── Course.kt         CoursePackage / CourseUnit / UnitGroup / SubtitlePack / Segment
│   │   ├── CourseRegistry.kt 课程注册表：扫描、导入、切换、课程 id 归一
│   │   ├── CourseZip.kt      zip 包解压与校验
│   │   ├── ReleaseEntry.kt   OSS catalog/release 入口解析（entry / units / assets 直连）
│   │   ├── Lrc.kt            LRC 解析，按时间定位句子
│   │   └── Paragraphing.kt   把句子聚成语义段（用于逐段循环）
│   ├── plan/PlanEngine.kt    学习计划：每日新学 + 复习间隔 + 任务生成
│   └── net/                  局域网与远端
│       ├── Lan.kt            HTTP 客户端（课程清单、拉包、日志）
│       ├── LanNet.kt         地址解析与规范化
│       ├── LanDiscovery.kt   局域网扫描
│       ├── ProgressSync.kt   学习进度 ↔ 中立文档映射、上传合并
│       ├── FeedbackApi.kt    反馈上报
│       ├── AppUpdate.kt      APK 检查更新与安装
│       ├── Prefetch.kt       预下载下一课
│       └── RemoteLog.kt      运行日志上报
│
├── player/
│   ├── PlaybackService.kt    Media3 前台服务：队列、循环、逐句、倍速、A-B、定时关闭、长按回绕
│   ├── PlaybackProgress.kt   续播起点计算：列表游标 + 句级进度叠加
│   └── PlaybackBus.kt        PlayState + 订阅总线，UI 只读它，写操作走 PlayerApi
│
└── ui/
    ├── AppRoot.kt            导航壳：Screen 枚举、底部 Tab、MiniPlayer、进度同步入口
    ├── theme/Theme.kt        配色、播放器暗色主题、贡献格色阶
    ├── VideoLauncher.kt      视频课外部播放器入口
    ├── components/
    │   ├── MiniPlayer.kt     全局迷你播放条 + 倍速文案
    │   ├── HoldDragPicker.kt 长按拖拽选择器
    │   └── VideoDialog.kt    视频课浮层
    └── screens/              一个文件一个页面
        ├── HomeScreen.kt     今日目标、继续学习、计划摘要
        ├── LibraryScreen.kt  课程库：搜索、分组、完成态
        ├── PlanScreen.kt     学习计划：生成、打卡、历史
        ├── PlaylistScreen.kt 播单
        ├── PlaylistDetailScreen.kt 播单详情/最近播放（范围选择、单条隐藏、清空撤销）
        ├── PlayerScreen.kt   播放页：字幕轨、A-B、定时、长按菜单、精听入口
        ├── PlayerInteraction.kt 播放页手势与交互辅助
        ├── PlayerSheets.kt   播放页底部面板
        ├── IntensiveScreen.kt 精听模式：一卡一句，左右滑切句
        ├── ImportScreen.kt   导入课程：扫局域网、选 zip、解压
        ├── ProfileScreen.kt  个人页：统计、贡献格
        ├── SettingsScreen.kt 设置：播放、显示、隐私、局域网
        ├── CacheScreen.kt    缓存管理
        └── AboutScreen.kt    关于与版本
```

## 三条主要数据流

**课程加载**：`ImportScreen` → `CourseRegistry.import()` → `CourseZip` 解压到 `data/courses/<id>` →
`CourseHolder.load()` → `CoursePackage`（单元 + 字幕包 + 音轨）。
2026-12-17 起 OSS 模式走另一条：先向 Hub 要 `/api/v1/catalog` 指针，`ReleaseEntry` 解析
`entry.json` → `units/*.json` → `assets/*` 直连地址，课程资源不经过 Hub 中转；课程改版后
`UnitAliases` 把旧 unit id 映射到新 id，进度按逻辑单元保留。本地模式行为不变。

**播放**：`PlayerApi.act { }` → `PlaybackService` → `PlaybackBus` 广播 `PlayState` → 各页面订阅。
字幕高亮由服务端 200ms ticker 推进 `currentSeg`，UI 只负责滚动。

**进度**：`Store` 本地落盘 `files/lingua-state.json` → `ProgressSync.push()` 上传本机贡献 →
后端合并 → 返回全量 → `ProgressSync.apply()` 回写。其他设备的每日时长单独存 `remoteDaily`，
展示时与本机相加，避免重复上报翻倍。

## 约定

- 页面只读 `StoreState` / `PlayState`，写操作统一走 `AppGraph.store.*` 与 `PlayerApi.act { }`。
- 新增页面：在 `ui/screens/` 建文件 → `AppRoot.kt` 的 `Screen` 加枚举 → `when` 加分支。
- 新增长的期任务不要动 `StoreState.completed` 的 key 格式（`课程id|单元id`），同步依赖它。
