# Lingua Android 交互改版 · 需求规格与实施计划

> 面向：接手开发的工程师（按初级水平写，尽量不依赖上下文）。
> 决策来源：[ux-audit-and-decisions.md](ux-audit-and-decisions.md)（为什么这么改、事实核查）。
> 可点击原型：`../prototype/ux-redesign.html` + `../prototype/NOTES.md`（长什么样、怎么点）。
> **动手前必读 [ux-redesign-build-plan.md](ux-redesign-build-plan.md)**：字段/JSON key、函数签名、任务顺序、状态机与冲突裁决以它为准；本文与原型冲突时按施工图的裁决表执行。
> **时点说明**：本文是改版时的规格快照。2026-12-17 起 `recentRange` 默认改为 `today`，
> 新增 `recentCustomDays`（1–365 天），预设含 90 天；长按「下一曲」新增显式回绕。
> 现行值以 `Store.kt` / `PlaybackService.kt` 为准。
> 本文只讲**怎么改**。所有行号基于 2026-12-09 的工作区，改之前请先 `git status` 确认没有别人的改动。

---

## 0. 先读这四件事

1. [ux-audit-and-decisions.md](ux-audit-and-decisions.md) —— 决策与事实（必读，第二章是"已定结论"）。
2. `../prototype/ux-redesign.html` —— 双击打开，点一遍。**界面长什么样以它为准**，本文只描述行为和代码改法。
3. [ux-redesign-build-plan.md](ux-redesign-build-plan.md) —— 施工图：字段、JSON key、函数签名、任务拆解与冲突裁决。
4. 本文的"阶段"顺序即建议实施顺序，前一个阶段没验收不要开始下一个。

**术语**（全文统一）：

| 词 | 含义 |
|---|---|
| 曲 | 队列里的一条（某一课，或某一课的某一句）。"上一曲/下一曲"= 队列前后移动 |
| 句 / 章 / 课 | 播放页"切什么"设置里的三个粒度，决定**按钮**切什么 |
| scope | 播放进度的归属。`learn` = 全局学习进度；`pl:<播单id>` = 某个播单自己的进度 |
| 失效 | 队列里某条已经播不了：课程包被移除、单元在新包里没了、音轨地址为空 |
| 播单三类型 | 自动·最近播放 / 自动·教材（只读）/ 自建 |

**全局约束**（违反会出事故）：

- 资源站端口固定 **31366**，不要用 8080。
- 打 APK 只能用 `python pack-app.py --notes "..."`，不要手改 `version.json`。
- 不要 `taskkill /IM python.exe /F`。
- 不要引入外部词典 / 音频 / 第三方教材资源。
- 本轮**不做 Git 提交**，除非明确要求。

---

## 阶段 0 · 准备（0.5 天）

| 步骤 | 命令 / 动作 |
|---|---|
| 跑通单测 | `./gradlew :app:testDebugUnitTest`（只有 `app/src/test`，无 androidTest） |
| 跑通构建 | `./gradlew :app:assembleDebug` |
| 读原型 | 双击 `prototype/ux-redesign.html`，把左侧面板的"跳到哪一屏"都点一遍 |
| 记下基线 | 记录当前 `lingua-state.json` 的字段，确认没有正在进行的播放 |

现有单测参考范式：`app/src/test/java/com/lingua/app/PlanEngineTest.kt`（纯数据构造 + 断言）、`PlayerInteractionTest.kt`。

---

## 阶段 1 · 数据层：进度分份 + 播放历史 + 反馈存储（P0）

这是后面所有功能的地基，**必须先做**。

### 1.1 现状

- 全局只有一份进度：`StoreState.lastCourseId / lastUnitId / lastSeg / lastAt`（`Store.kt:119-137`）。
- 写入点只有三处，都在播放服务里：`PlaybackService.kt:390`（起播）、`:551`（点句）、`:1495`（ticker 每 ≥10 秒）。
- 播单播放走 `setQueue → playQueueAt → startPlayback`，因此**必然回写全局进度**；计划队列的 `Ref.seg = -1` 会被当成 0，**起播即把该课进度清零**（`PlaybackService.kt:783` + `:390`）。
- 持久化：单文件 `filesDir/lingua-state.json`，手写 `org.json`，**没有版本号、没有迁移框架**。读取在 `parse()`（`Store.kt:172-265`），写入在 `toJson()`（`:315-360`），落盘在 `commit()`（`:362-369`，整文件同步覆写，无临时文件，写失败只吞异常）。
- 没有 Store / ProgressSync 的单测。

### 1.2 要新增的数据结构

在 `Store.kt` 的 `StoreState`（`:119-137`）里新增四个字段，**全部带默认值**：

```kotlin
// 播单进度：playlistId -> "courseId|unitId" -> seg（句索引）
val playlistProgress: Map<String, Map<String, Int>> = emptyMap()
// 最近播放历史：按最后播放时间倒序，同一课只留一条
val history: List<HistoryEntry> = emptyList()
// 从"最近播放"里隐藏掉的 "courseId|unitId"
val recentHidden: Set<String> = emptySet()
// 意见反馈
val feedbacks: List<Feedback> = emptyList()
```

```kotlin
data class HistoryEntry(val courseId: String, val unitId: String, val at: Long)
data class Feedback(
    val id: String,              // 客户端生成，格式 "fb-<epochMillis>"
    val text: String,
    val contact: String = "",
    val withDiag: Boolean = true,
    val status: String = "draft", // draft | pending | sent | read | resolved
    val createdAt: Long = 0L,
    val updatedAt: Long = 0L,
    val reply: String = ""         // 服务端回的答复，可为空
)
```

在 `Settings`（`Store.kt:18-45`）新增一个字段：

```kotlin
val recentRange: String = "yesterday"   // yesterday | 3 | 7 | 10 | 30 | all
```

### 1.3 落盘必须改的四处（漏一处就会重启丢数据）

| # | 位置 | 要做什么 |
|---|---|---|
| 1 | `StoreState` 数据类 `Store.kt:119-137` | 加字段（1.2） |
| 2 | `parse()` 读取块 `Store.kt:172-265` | 用 `o.optJSONObject(...)` 读出来；**并加进 `return StoreState(...)` 的构造调用（`:250-264`）** |
| 3 | `toJson()` `Store.kt:315-360` | `o.put(...)` 写出去 |
| 4 | `ProgressSync` | **本轮不同步**，不用改（见下方"为什么可以不同步"） |

**为什么可以不同步**：`ProgressSync.merge`（`:256-362`）结尾是 `return st.copy(...)`，只显式重写它列出的字段；没出现在 `copy` 里的新字段沿用本地值，随后 `commit` 用当前 state 全量重写文件，所以不会被远端清掉。服务端 `backend/hub/progress.py:86-162` 也会丢弃未知顶层 key。（这一条已核实，别再怀疑。）

**降低出错概率的做法（建议照做）**：把每个新字段的读写抽成 `internal` 顶层函数，例如

```kotlin
internal fun readPlaylistProgress(o: JSONObject): Map<String, Map<String, Int>>
internal fun writePlaylistProgress(o: JSONObject, v: Map<String, Map<String, Int>>)
```

`parse()` / `toJson()` 只调用它们。这样可以**脱离 Context 写纯 JVM 单测**（`Store` 构造函数要 Context，现有单测跑不了）。

### 1.4 新增写接口（都走 `mutate`）

```kotlin
fun setPlaylistProgress(playlistId: String, courseId: String, unitId: String, seg: Int)
fun playlistProgress(playlistId: String, courseId: String, unitId: String): Int   // 没有记录返回 0
fun clearPlaylistProgress(playlistId: String)                                     // 删播单时用
fun touchHistory(courseId: String, unitId: String)      // 去重后插到队首，at = now，截断到 200 条
fun hideFromRecent(key: String) / fun unhideFromRecent(key: String) / fun clearRecent()
fun saveFeedback(f: Feedback) / fun deleteFeedback(id: String)
```

`touchHistory` 的去重规则：先删掉同 `courseId|unitId` 的旧记录，再插到队首。

### 1.5 验收

1. `./gradlew :app:testDebugUnitTest` 通过，新增的单测覆盖：四个字段的读→写→读往返；`touchHistory` 去重与 200 条截断；`recentHidden` 增删。
2. 手动：装 Debug 包，播放一课 → 杀进程 → 重开 → 进度还在（说明 `parse()` 没漏）。
3. 手动：把 `lingua-state.json` 里新字段删掉再启动，App 不崩、字段回到默认值。

### 1.6 风险

- `parse()` 漏加构造参数 → **静默丢数据**，单测必须覆盖。
- `commit` 是整文件同步写、没有临时文件：写到一半被杀会损坏整个状态文件，而 `read()` 遇到异常直接返回空 `StoreState`（`:168-170`），旧文件会被下次 commit 覆盖。**建议顺手改成"写 `lingua-state.json.tmp` → `rename`"**，属于低风险改进，但不要在这一步顺手改别的。
- 反馈列表不要无限增长：`saveFeedback` 里限制最多 200 条。

---

## 阶段 2 · 播放服务（P0）

### 2.1 进度按 scope 路由

**目标**：播单播放不再污染全局进度；计划队列从断点续播而不是从第 1 句。

改动清单：

| 位置 | 现状 | 要改成 |
|---|---|---|
| `PlaybackService.kt:213-215` | 只有 `queue / queuePos / queueLabel` | 新增 `private var playScope: String = "learn"` |
| `setQueue(refs, startIndex, label)` `:721-737` | 无 scope | 新增参数 `scope: String = "learn"`，赋值给 `playScope` |
| `setPlanQueue(tasks, startIndex)` `:740-747` | 无 scope | 固定 `playScope = "learn"` |
| `playFrom(...)` `:302-316` | 会 `clearQueue()` | `playScope = "learn"` |
| `playQueueAt(index)` `:763-787` | `if (item.ref.seg >= 0) item.ref.seg else 0` | `ref.seg >= 0` 用 `ref.seg`；否则 `learn` 取 `store.state.value.lastSeg`（且 `lastUnitId == unitId`），`pl:<id>` 取 `store.playlistProgress(id, cid, uid)`；都没有才用 0 |
| `startPlayback` `:390` | `store.setLast(u.id, currentSeg, cid)` | 改成 `writeProgress(u.id, currentSeg, cid)`：scope 为 `learn` 才调 `setLast`；否则调 `setPlaylistProgress` |
| `playSegment` `:551` | 同上 | 同上 |
| ticker flush `:1495` | 同上 | 同上 |
| `PlayState`（`PlaybackBus.kt:12-43`） | 没有 scope | 新增 `val playScope: String = "learn"`、`val playScopeLabel: String = ""`，在 `startPlayback` 的 `emit`（`:355-367`）里带上 |

`playScopeLabel` 是给 UI 显示的：播单播放时写成 `播单「<播单名>」`，其余写 `今日学习` / `继续学习`。

### 2.2 队列失效处理 + 播不了就跳过

**现状**：

- `setQueue` 会过滤失效引用（`:723-726`），但 `setPlanQueue` 不过滤（`:740-747`）。
- `playQueueAt` 校验失败（课程包缺失 `:766-770`、单元缺失 `:771-775`）只 `patch error` 然后 `return`，**`queuePos` 不动、不推进** → 队列卡死。
- `onPlayerError`（`:1295-1314`）换一条音轨重试一次，仍失败就停住报错，**不跳、不重试、无超时**。
- buffering 只用于显示（`:1514`），没有任何超时。

**要改成**：

1. `QueueState`（`PlaybackBus.kt:49-55`）新增两个字段，UI 才能置灰和标"稍后重试"：

```kotlin
val invalid: Map<Int, String> = emptyMap(),  // 下标 -> 失效原因
val retry: Set<Int> = emptySet()             // 加载超时被跳过的下标
```

2. `setPlanQueue` 也做失效过滤，但**保留失效项在队列里**（置灰），只是不参与自动推进。
3. `playQueueAt` 失败时不再 return 卡住：把该下标写进 `invalid`，`publishQueue()`，然后 `advanceToNextValid()`；找不到可播的就 `patch { isPlaying = false }` 并给出提示。
4. 新增"加载超时"：在 `startPlayback` 记录 `loadStartedAtMs = SystemClock.elapsedRealtime()`；在 ticker（`:1317-1526`，200ms 一拍，已有 `nowMs`）里判断
   `if (buffering && now - loadStartedAtMs > LOAD_TIMEOUT_MS)` → 视为超时。常量 `LOAD_TIMEOUT_MS = 10_000L`。
5. 超时或 `onPlayerError` 失败时的处理：
   - 手动播放（用户点了某一条）→ **不自动跳**，只 `patch error`，由 UI 给「重试 / 跳过」。
   - 自动推进（顺序播放到下一条）→ 把该下标加入 `retry`，跳到下一条；`stallCount++`。
   - `stallCount >= 3` → 停止，`patch error = "连续 3 条都加载不出来，已停在「<课名>」。先确认网络或把这几课缓存下来。"`，并把 `stallCount` 归零。
   - 任何一条**成功起播**（`buffering` 变 false 且 `isPlaying`）→ `stallCount = 0`。
6. 判定"能不能播"的现成工具（不要自己造）：

| 判断 | 用什么 |
|---|---|
| 课程包在不在 | `AppGraph.registry.get(courseId)`（`CourseRegistry.kt:215-231`；内置被隐藏 / 解析失败返回 null） |
| 单元在不在 | `registry.unitOf(courseId, unitId)`（`:321-322`） |
| 音轨地址空不空 | `CourseHolder.trackOf(unit, variant)`（`Course.kt:375-377`，找不到时 `url` 为空） |
| 是否已缓存 | `AppGraph.cache.isUnitCached(courseId, unit)`（`Cache.kt:67-68`） |

   失效原因文案：课程包缺失 → `课程已移除`；单元缺失 → `课程包里没有这一课`；音轨为空 → `没有可用音频`。

### 2.3 最后一课边界：不静默回绕 + 给动作

**现状**：`jumpLesson`（`:670-699`）越界只 `patch error`（`"已经是队列最后一个"` / `"已经是最后一课"`），不回绕；`nextChapter / prevChapter` 会回绕（`:599`、`:610`）；`loopMode == "queue"` 时 `STATE_ENDED` 会回到第一条（`:1272`）。

**结论**：**"列表循环"这一档已经存在**（`settings.loopMode = "queue"`，`PlayerScreen.kt:1258` 的文案就是"列表循环"），不用新增。缺的是"到边界时给可点动作"。

要改成：

1. `PlayState` 新增 `val boundary: String? = null`（`"first"` / `"last"` / null）。
2. `jumpLesson` / `skipNext` / `skipPrev` 在越界时，除了 `patch error`，再 `patch { boundary = "first"/"last" }`；任何一次成功跳转把它清成 null。
3. 服务新增两个方法给 UI 调：

```kotlin
fun restartQueue()          // 回到队列第一条可播项（等价于 playQueueAt(firstValid)）
fun restartCourse()         // 没有队列时，回到当前课程第一课
```

4. `loopMode == "queue"` 时到边界**不要**显示边界条（它本来就回绕）。

### 2.4 队列落盘

**现状**：队列只在内存（`:213-215`），`onTaskRemoved`（`:271-274`）只 pause + `stopSelf()`，`onDestroy`（`:276-289`）不落盘任何东西，进程被杀就丢。

要改成：

1. `StoreState` 新增（阶段 1 一起加）：

```kotlin
val queueRefs: List<Ref> = emptyList(),
val queueStages: List<Int> = emptyList(),
val queuePos: Int = -1,
val queueLabel: String = "",
val queueScope: String = "learn"
```

2. `publishQueue()`（`:796-805`）里同步调 `store.mutate { ... }` 落盘。队列变化很少，整文件写可接受。
3. 服务 `onCreate`（`:224-267`）在 `AppGraph.init` 之后调 `restoreQueue()`：把落盘队列读回 `queue / queuePos / queueLabel / playScope` 并 `publishQueue()`，**不自动起播**。UI 上表现为"播放列表还在，点继续就从断点播"。
4. `clearQueue()` / `stopPlayback()`（`:789-794`、`:808-825`）要清掉落盘队列。

### 2.5 学习时长不再丢

**现状**：`pendingMs`（`:219`）只在 `p.isPlaying` 时累加（`:1486-1491`），满 10 秒才 flush（`:1492-1498`）；`pause()`（`:706`）、`stopPlayback()`、`onTaskRemoved`、`onDestroy` 都不 flush → 最多丢 10 秒。

要改成：抽一个 `private fun flushPending()`（`pendingMs > 0` 时 `store.addSeconds(pendingMs / 1000L)` + 按 2.1 的 `writeProgress` + `pendingMs = 0`），在 `pause()`、`stopPlayback()`、`onTaskRemoved`、`onDestroy`、以及 ticker 的"不播放"分支（`:1499-1501`）里调用。

### 2.6 验收

| 场景 | 期望 |
|---|---|
| 播单里听 A 课到第 40 句 → 回首页点「继续学习」 | 仍然从学习进度播，不被播单影响 |
| 首页「开始今日学习」 | 从该课上次听到的那一句开始，不是第 1 句 |
| 队列里有课程已被移除的项 | 置灰 + 标原因；顺序播放自动跳过；不卡死 |
| 断网 + 未缓存，连续播 3 条 | 10 秒一条自动跳过并标"稍后重试"，第 3 条失败后停下并说明 |
| 手动点一条播不了的 | 不自动跳，出现「重试 / 跳过」 |
| 播到最后一条再点下一曲 | 出现边界条 + 「回到第一条 / 打开播放列表」，不静默回绕 |
| 听 5 秒后暂停 / 划掉应用 | 学习时长不丢（对比「我的」里的总时长） |
| 杀进程后重开 | 播放列表还在，位置还在 |

### 2.7 风险

- `playQueueAt` 现在有"失败不推进"的保护（注释写了"避免显示已切、实际没切"）。改成推进时，**必须先 `publishQueue()` 再起播**，否则 UI 会显示错位。
- ticker 是主线程 Handler（`:89`），新增的超时判断每 200ms 跑一次，注意别做重活。
- 不要在 `startPlayback` 的协程里直接改 `queuePos`（有 `generation` / `request` 校验，`:403`）。

---

## 阶段 3 · 播放页方案 B + 迷你条手势（P0）

**原型为准**：`prototype/ux-redesign.html` 的播放页。

### 3.1 播放页要改的区域

| 区域 | 现状 | 要改成 |
|---|---|---|
| 工具行 `PlayerScreen.kt:1064-1121` | 倍速 / 循环 / AB / 逐句停 / 收藏 五个 `ToolChip` | 四个：**队列（常显）/ 倍速 / 收藏 / 更多** |
| 播放列表 chip `:302-323` | 只在 `queueRefs.size > 1` 时显示 | 去掉这个条件，**常显**；从顶栏挪到工具行第一格，文案 `队列 2/5` |
| 章节行 `:274-300` | 顶栏已有一处 | **保留这一处**，工具行和更多菜单里不要再出现章节入口 |
| 粒度切换 `:560-581`（字幕列表头） | 逐句 / 章节 二选一 | 改成三档 `句 / 章 / 课`，挪到传输键下方做成一个可点的 chip：`上一首/下一首切：句`（点一下换档） |
| 听法 | 循环是 `LoopDialog`（`:1243`）、遍数是 `RepeatDialog`（`:1323`）、AB 在 `:889-954`、逐句停在设置里 | 收成**一个**单选面板「听法」：顺序播放 / 列表循环 / 单句循环 / 章节循环 / 逐句暂停 / AB 复读，底部是"每句/每章听几遍"。互斥时 toast 说明"已切到 X，自动关闭 Y" |
| 字幕切换 | 更多菜单 `:341-458` 目前没有这一项 | **保持在更多里做成一行**：`字幕显示 · 中英 ›`，点一下按 `both → en → zh → both` 循环；新增 `Settings.subtitleDisplay`，默认 `both`（播放页/精听页共用）。不要做三档分段控件（见施工图裁决 1/2） |
| 顶栏标题区 `:253-273` | `课程 · Lesson N · trackLabel · 离线` | 追加一行 `进度来源：今日学习 · 第 13 句`（读 `PlayState.playScopeLabel` + `currentSeg`） |
| 播放列表弹层 `QueueDialog` `:1407` | 列表 | 支持置灰（读 `QueueState.invalid`）、标"稍后重试"（读 `retry`）、点失效项给提示、移出某条（只影响这次队列） |
| 边界条 | 无 | `PlayState.boundary != null` 时，在传输键下方显示提示条 + 两个按钮：调 `restartQueue()` / `restartCourse()`，或打开播放列表 |
| 加载条 | 无 | `buffering && segments.isEmpty()` 时显示"正在加载…"，手动播放时附「重试 / 跳过」 |

**按钮语义不变**：上一首/下一首仍按"切什么"设置切（`skipNext / skipPrev`，`:615-657`）；**左右滑固定切曲**（`nextLesson / prevLesson`）。

### 3.2 迷你条加左右滑

**现状**：`MiniPlayer.kt:68-173` 整条 `clickable { nav.openPlayer() }`（`:83`），三个按钮走 `skipPrev() / toggle() / skipNext()`（`:132-163`），**没有任何手势**。

要改成：

1. 在**文本区**（`:108-130` 那个 `Column(Modifier.weight(1f))`）上加 `pointerInput`，不要加在整条 Row 上，避免和三个 `IconButton` 抢手势。
2. **播放页的滑动只挂在歌词区**（真代码里就是字幕区那个 `Box`，`PlayerScreen.kt:461-824`），**不要做成整页可滑**——顶栏、章节行、进度条、工具行都不应该响应滑动。
3. 判定逻辑照抄播放页：`resolveLessonSwipe(dragX, velocityX, threshold)`（`PlayerInteraction.kt:6-16`，返回 `1` 下一课 / `-1` 上一课 / `null` 不动），阈值 `64.dp.toPx()`（参考 `PlayerScreen.kt:207`）。
4. **事件挂文本区，视觉位移挂整条 Row**：`graphicsLayer { translationX = dragX * 0.08f }`（参考 `PlayerScreen.kt:545`），并浮出「‹ 上一曲 / 下一曲 ›」提示。拖动不触发打开播放页，普通点击仍打开。
5. 松手后调 `PlayerApi.act { if (dir > 0) it.nextLesson() else it.prevLesson() }`；越界用 `UiToast.show("已经是最后一课")`（`AppRoot.kt:147-158`）。
6. 迷你条第一次出现时给一次提示：`播放条可以左右滑，切上一曲 / 下一曲`（用 `UiToast`，只提示一次，状态放内存即可）。

### 3.3 验收

- 工具行四格、章节只有顶栏一处、字幕在"更多"里。
- 播放列表常显，点开能跳、能移出；失效项置灰。
- 「切：句」时按钮切句、「切：课」时按钮切曲；**滑动永远切曲**。
- 迷你条左滑 → 下一曲；滑完不会误触打开播放页；正常点一下仍进播放页。
- 边界条、加载条、进度来源行都出现。

---

## 阶段 4 · 首页整卡可点 + 积压并入今天（P0）

### 4.1 首页今日计划整卡可点

**现状**：`PlanTodayCard`（`HomeScreen.kt:196-324`）的 `Column`（`:203-209`）没有 `clickable`；只有「开始今日学习」按钮（`:285-308`）和底部「详情」行（`:311-322`）能点；「积压 N 项」是纯文字（`:276-283`）。

要改成：

1. 给 `Column`（`:203-209`）加 `clickable`，行为与原按钮一致：`PlayerApi.act { it.setPlanQueue(tasks, start) }` + `nav.openPlayer()`。
2. **删掉**「开始今日学习」按钮（`:285-308`）。
3. 「计划详情」保留成一个独立小按钮（放在卡片右下），Compose 里内层 `clickable` 会消费点击，外层不会误触发。
4. 卡片上加两行说明文字（照原型）：
   - `点这张卡片开始：从「<第一项未完成>」第 N 句接着听，播完自动进入下一项，已学的不重播。`
   - `其中 M 项是之前没听完的，已并入今天`（有并入项时才显示）
   - `K 项已失效（课程被移除），不会自动播`（有失效项时才显示）
5. 「积压 N 项」文字改成上面的"并入今天"文案（配合 4.2）。
6. `start` 的算法保持"第一个未完成项"（`:290-292`），但要跳过失效项。

### 4.2 积压不堆积：并入今天

**现状**：`PlanEngine.stats`（`:126-145`）里 `todayTasks` 只取 `date == today`（`:130`），`overdue` 是"过去所有未完成"（`:131-134`）；计划页有独立积压区（`PlanScreen.kt:181-201`，`showOverdue` 状态在 `:75`，最多 `take(20)` `:195-200`）；首页积压项**不进队列**，只能去计划页一条条点。积压会无限增长。

要改成（**只改 `stats`，不要动 `build()`**）：

1. `PlanStats`（`PlanEngine.kt:22-31`）新增 `val deferred: List<PlanTask> = emptyList()`。
2. `stats()` 里：
   - `overdue` 保持原算法不变（兼容现有调用）。
   - `todayTasks = (overdue + todayTasks)`，按 `(date 升序, stage 升序)` 排序 → **逾期最久的优先**。
   - 若合并后超过 `plan.maxDaily`：`todayTasks = take(maxDaily)`，多出来的放进 `deferred`。
   - 复习日期仍按首学日算，**补听不把后面的复习整体后移**。
3. 计划页：**删掉积压区**（`:181-201` 与 `showOverdue` `:75`），任务行上标注来源，例如 `复习 1 · 补 12 月 6 日 没听完的`；有 `deferred` 时在卡片底部显示 `还有 N 项顺延到明天`。
4. 首页与计划页都要用**合并后**的 `todayTasks` 去构造队列。
5. 补 `PlanEngineTest` 用例：
   - 昨天没学 → 今天的清单 = 昨天未完成 + 今天新排。
   - 合并后超过 `maxDaily` → 只留 `maxDaily`，其余在 `deferred`。
   - 全部完成 → `todayTasks` 不含已完成项。

### 4.3 验收

- 整张计划卡片可点；没有按钮了；「计划详情」单独可点且不会触发播放。
- 漏学一天后，首页和计划页都能看到"其中 N 项是之前没听完的"，且这些项**在今天的队列里**。
- 积压区消失；连续漏 7 天以上时今天会变多，但不会超过 `maxDaily`，超出部分显示"顺延到明天"。

---

## 阶段 5 · 播单三类型 + 播单页重做（P1）

**原型为准**：播单 tab。

### 5.1 三种播单

| 类型 | 来源 | 能否编辑 | 进度 scope |
|---|---|---|---|
| 自动·最近播放 | `StoreState.history` | 只能隐藏单条 / 清空 | `learn`（镜像学习进度） |
| 自动·教材 | `AppGraph.registry.all()` 动态生成 | 只读；可"不再显示" | `pl:course-<courseId>` |
| 自建 | `StoreState.playlists` | 加 / 删 / 排序 / 重命名 / 删除 | `pl:<playlistId>` |

- 教材播单**不落盘**，每次进页面时按当前课程列表生成；课程包更新后条目自动跟着变。
- 播单 id 约定：自建沿用现有 `pl-<millis>`；教材用 `course-<courseId>`；最近播放固定 `recent`。
- 「不再显示」复用现有隐藏机制（内置课程 `settings.hiddenBuiltIn`，导入课程 `registry.remove`），**不要新造字段**。
- 自建播单要补上**单项删除**：`Store.removeFromPlaylist`（`Store.kt:487-495`）已存在但没有任何 UI 调用，直接接上即可。

### 5.2 播单页

- 只放**播单卡片**，不平铺单集。卡片显示：名称、类型标签、条数、已听进度、上次播放时间。
- **正在播放的播单要能一眼看出来**：卡片加「正在播」徽标 + 品牌色描边；播单详情页标题旁同样标「正在播」。判断依据是当前队列来源（`playScope` 以 `pl:` 开头时取播单 id）。
- **点卡片 = 展开详情**（新屏 `Screen.PlaylistDetail`，用 `AppRoot` 里一个 `mutableStateOf<String?>` 存当前播单 id，参考现有 `importIntent` 的写法 `AppRoot.kt:99`）；**点播放键 = 立即播**（从该播单自己的进度）；**长按 = 管理面板**。
- 详情页：
  - 最近播放：顶部有范围选择（昨日 / 最近 3、7、10、30 天 / 全部，读写 `settings.recentRange`），每条有 ✕（写 `recentHidden`），底部有「清空最近播放」，删除后 5 秒内可撤销（撤销用内存里保存的上一份 `recentHidden`）。
  - 教材：单元列表 + 搜索 + 「全部 / 没听过 / 听过」筛选；每课显示「播单进度 第 N 句」，若 `learn` 进度更靠前再显示「学习进度 第 M 句 · 改从学习进度继续」。
  - 自建：条目列表 + 单项 ✕。
- 「昨日」的口径 = **今天 + 昨天**（否则大多数时候是空的）。
- 进播单播放时，队列来源标成播单名，`playScope = "pl:<id>"`。

### 5.3 验收

- 播单页三区：最近播放 / 教材 / 我的播单。
- 从播单甲听 A 课到第 40 句 → 首页「继续学习」仍在学习进度；从播单甲再进 A 课 → 从第 40 句。
- 教材播单只读，长按只有「不再显示 / 管理教材」。
- 范围切换、单条隐藏、清空、撤销都生效，且**不动学习记录**。

---

## 阶段 6 · 教材降级 + 底部 4 个 tab（P1）

**现状**：底部 5 个 tab（`AppRoot.kt:170-178` 的 `TABS`）；`rootTab()`（`:164-168`）把 `Settings/Cache/Storage/About → Profile`、`Import → Library`；`Screen` 枚举在 `:88`；`key(revision)` 在 `:260` 包裹除 `Import` 外的所有屏。

要改成：

1. `TABS` 去掉 `Library` 项 → 今日 / 播单 / 计划 / 我的。
2. `rootTab()` 重新归属：`Library`（管理教材）和 `Import` → `Playlist`；`PlaylistDetail` → `Playlist`。**否则从"管理教材"进去时底部高亮会丢。**
3. `Screen.Library` **保留**，但只作为"管理教材"屏（不再进 tab），内容不变（导入 / 检查更新 / 缓存 / 移除 / 损坏包处理）。
4. 入口：
   - 播单页右上角齿轮 → `Screen.Library`。
   - 我的页加一行「管理教材」。
5. 原先跳 `Screen.Library` 的地方改成打开对应**教材播单详情**：`HomeScreen.kt:407-411`（课程轮播）、`PlayerScreen.kt:1315-1318`（`goToCourse`）。
6. 「我的」里补上现在缺的入口：App 更新（当前只有设置页 `:419-463` + 冷启动弹窗）、存储空间（现在只在设置页 `:535`）。

### 验收

- 底部 4 个 tab；从播单页齿轮能进管理教材；管理教材里导入/更新/缓存/移除都还能用。
- 从首页课程卡、播放页标题进的是教材播单详情（单元列表），不是管理页。

---

## 阶段 7 · 意见反馈（P1）

**原型为准**：我的 → 意见反馈（左侧面板有"网络"开关可以模拟离线）。

### 7.1 App 端

1. 存储用阶段 1 的 `StoreState.feedbacks`。
2. 新屏 `Screen.Feedback`（列表）+ `Screen.FeedbackEdit`（编辑）。
   - 列表：每条显示时间、状态徽标（草稿 / 待提交 / 已提交 / 已读 / 已解决）、内容摘要；点开可改；可删。
   - 编辑：文本域 + 可选联系方式 + 「附带诊断信息」开关（默认开）。
3. 诊断信息内容（**不要带字幕文本、不要带文件名列表**）：版本号 + versionCode、机型 + Android 版本、当前页面、正在播的课、最近一次日志编号（R 开头）。
4. 提交逻辑：
   - 能连上资源站 → `POST`，成功标 `sent`；失败标 `pending`。
   - 连不上（`LanNet.blockReason` 非空，或超时）→ 标 `pending`，列表顶部显示横幅"没连上资源站，新写的反馈会先存在本机，联网后自动提交"。
   - 已 `sent` 的条目被修改后重新提交（服务端按 id 覆盖）。
5. 自动提交：复用 `AppRoot.kt:193-200` 那个"进前台一次 + 每 5 分钟"的循环（和 `ProgressSync` 一起跑），把 `pending` 的按顺序提交；同时 `GET` 拉回状态与 `reply`。
6. 网络层照抄现成实现，不要新造：
   - POST JSON → `RemoteLog.post`（`RemoteLog.kt:189-232`，8s 连接 / 30s 读超时）。
   - GET + JSON 解析 + `Result<T>` → `AppUpdater.check`（`AppUpdate.kt:49-104`，`connect` 在 `:195-202`）。
   - 基地址 → `LanClient().baseUrl(host, port)`（`Lan.kt:47-49`）。

### 7.2 Hub 端

**现状**：路由在 `backend/hub/routes.py:11-106` 的 `build_router()`，一行一条 `r.add("METHOD", r"regex", "action")`；`/api/app/log` 的实现是 `api_legacy.py:165-171`（往 `cfg.logs / "app.log"` 追加一行 JSON）；`ApiLegacy` 已经在 `http.py:630` 的 `Handler` 基类里；`do_PATCH` 已存在（`http.py:700`）；**鉴权 `_token_ok`（`http.py:679-685`）定义了但没有任何调用点，等于没鉴权**；GET 列表的先例是 `api_v1.py:127-141` 的 `v1_jobs`（`limit/offset/status/...`）。

要改成：

1. `routes.py` 加三行：

```
r.add("POST",  r"/api/feedback",            "legacy_feedback_post")
r.add("GET",   r"/api/feedback",            "legacy_feedback_list")
r.add("PATCH", r"/api/feedback/(?P<id>[^/]+)", "legacy_feedback_patch")
```

2. 三个 action 写在 `backend/hub/api_legacy.py`（不用改 `http.py`）。
3. 落盘：`cfg.logs / "feedback.jsonl"`，写法照 `api_legacy.py:168-170`（`open(..., "a", encoding="utf-8")` + `json.dumps(p, ensure_ascii=False) + "\n"`）。
4. **幂等**：Hub 现在没有任何去重先例。POST 时要自己实现——读 `feedback.jsonl` 按客户端 `id` 查重，已存在就返回原记录（不追加）。数据量小，先用"读全文件"即可；如果以后量大再换索引。
5. `GET` 支持 `since` / `status` / `limit` / `offset`，返回 `{"items": [...], "total": n}`。
6. `PATCH` 更新状态（`read` / `resolved`）和 `reply`；实现方式是"读全文件 → 改 → 重写"，注意加进程内锁。
7. 补测试：`backend/tests/test_routes.py:18-22` 会校验每个 action 在 `Handler` 上可调用，`:31-62` 可加路径断言。

### 7.3 验收

- 断网写一条 → 状态"待提交"；恢复网络 → 自动变"已提交"，不用再点。
- 已提交的条目可以改，改完重新提交，服务端不产生重复记录。
- 开发侧 `GET /api/feedback` 能拉到历史；`PATCH` 标成已解决后，App 下次联网能在列表里看到状态和答复。

---

## 阶段 8 · 闭环缺口（P2，按顺序修）

来自 [ux-audit-and-decisions.md](ux-audit-and-decisions.md) 第三章，逐条都是"点下去的后果没讲清 / 没闭环"。

| # | 问题 | 位置 | 要改成 |
|---|---|---|---|
| 1 | 教材页点单元卡片会立刻起播并清空队列，但**不跳播放页**；旁边的展开图标同样起播但会跳 | `LibraryScreen.kt:455-466`、`:511-524` | 两个入口统一成"点了就进播放页" |
| 2 | 课程包 id 相同直接覆盖，无提示 | `CourseRegistry.kt:401-409` | 覆盖前二次确认，并说明"进度保留，变化的音频/字幕缓存会重新下载" |
| 3 | 缓存页「清理全部」删的是**所有课程**的音频，确认框只显示当前课体积 | `CacheScreen.kt:107-109`、`:216-239` | 确认框写清范围和总量 |
| 4 | 删除正在播放的课的缓存无处理 | `CacheScreen.kt:196-207` | 禁止删除并说明，或先停播 |
| 5 | 移除课程不可撤销；内置课程只是隐藏，没有恢复入口 | `CourseRegistry.kt:345-350` | 「关于内容」里加"恢复内置课程" |
| 6 | 播单没有单项删除 | `PlaylistScreen.kt:107-133` | 接上 `Store.removeFromPlaylist`（阶段 5 已含） |
| 7 | 收藏/播单同步以服务端为准，本地新增收藏不补回；同步状态只在设置页可见 | `ProgressSync.kt:300-336`、`SettingsScreen.kt:373-382` | 合并时补回本地新增；首页/我的显示上次同步时间 |
| 8 | 计划页文案「已完成的复习保留，只重排还没发生的日程」与实现不符（改参数会重算所有历史日期） | `PlanEngine.kt:68-111`、`Store.kt:91-101` | 改文案，或改实现只影响未来 |
| 9 | 循环与逐句暂停互斥时界面无提示 | `PlaybackService.kt:833-855` | 切换时 toast 说明关掉了什么（阶段 3 的听法面板已含） |
| 10 | A-B 区间在切句/切章/切课/拖出区间时被静默清掉 | `PlaybackService.kt:341,544,578,712` | 清除时给提示 |
| 11 | 章节跳转越界或没有时间轴时静默不动 | `PlaybackService.kt:504-511` | 给提示 |
| 12 | 改音轨会打断播放 | `PlaybackService.kt:926-932` | 切换前提示 |
| 13 | 导入成功后不跳转，只在顶部显示一行 | `ImportScreen.kt:124` | 成功后跳到教材播单详情或给明确下一步 |

---

## 附：改动文件总览

| 文件 | 阶段 |
|---|---|
| `data/store/Store.kt` | 1、2（队列落盘字段） |
| `data/plan/PlanEngine.kt` | 4 |
| `player/PlaybackBus.kt`（`PlayState` / `QueueState`） | 2、3 |
| `player/PlaybackService.kt` | 2 |
| `ui/AppRoot.kt`（`Screen` / `TABS` / `rootTab`） | 5、6、7 |
| `ui/screens/PlayerScreen.kt`、`PlayerSheets.kt` | 3 |
| `ui/components/MiniPlayer.kt` | 3 |
| `ui/screens/HomeScreen.kt`、`PlanScreen.kt` | 4 |
| `ui/screens/PlaylistScreen.kt` + 新增播单详情屏 | 5 |
| `ui/screens/LibraryScreen.kt`（降级为"管理教材"） | 6 |
| 新增 `ui/screens/FeedbackScreen.kt` + `data/net/FeedbackApi.kt` | 7 |
| `backend/hub/routes.py`、`backend/hub/api_legacy.py`、`backend/tests/test_routes.py` | 7 |
