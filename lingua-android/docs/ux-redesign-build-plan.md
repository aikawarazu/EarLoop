# Lingua Android 交互改版 · 施工图（初级开发可执行版）

> 这是 [ux-redesign-spec.md](ux-redesign-spec.md) 的**施工补充**，不是替代：spec 讲"改什么行为"，本文讲"按什么顺序、写哪个函数、存什么 JSON、怎么算做完"。
> 界面以 `../prototype/ux-redesign.html` + `../prototype/NOTES.md` 为准；行为以 spec 各阶段"验收"为准；两者冲突时按本文第 1 节裁决，不要自己发明交互。
> 路径约定：代码短路径（`data/store/Store.kt`、`ui/...`、`player/...`）相对 `app/src/main/java/com/lingua/app/`；`backend/...` 相对**仓库根目录**；原型路径相对 `lingua-android/docs/`；所有命令在仓库根目录执行。行号基线 2026-12-09，**用符号名找代码，不要只按行号找**。
> **时点说明**：本文是施工图快照。2026-12-17 起 `recentRange` 默认 `today`，新增 `recentCustomDays`（1–365 天），预设含 90 天；长按「下一曲」新增 `wrapAtEnd` 回绕。现行值以代码为准。

## 文档分工

| 文件 | 什么时候看 |
|---|---|
| `docs/ux-audit-and-decisions.md` | 想知道"为什么这么改"、事实依据 |
| `prototype/ux-redesign.html` + `prototype/NOTES.md` | 想知道"长什么样、点哪里" |
| `docs/ux-redesign-spec.md` | 想知道"每个阶段具体改哪些界面/服务" |
| **本文** | 动手写代码时：字段、JSON key、函数签名、任务顺序、测试与验收 |

---

## 1. 开工前必须接受的 9 条裁决

这些是核对原型、spec 和真代码后定下的口径。照做即可，不要重新讨论。

| # | 冲突 / 空白 | 最终决定 | 理由与出处 |
|---|---|---|---|
| 1 | 字幕切换样式 | **"更多"里一行**：`字幕显示 · 中英 ›`，点一下按 `both → en → zh → both` 循环。**不做三档分段控件**。spec 第 282 行的"三档分段控件"作废 | `prototype/NOTES.md:39` 明确要行样式；原型 `ux-redesign.html` 的 `data-act="sub"` 就是点一下切换 |
| 2 | 字幕显示的数据字段 | 新增 `Settings.subtitleDisplay: String = "both"`，合法值 `both / en / zh`；**默认 `both` 保持现有行为**（现在 `PlayerScreen.kt` / `IntensiveScreen.kt` 都是英文行 + 有中文就显示中文）。播放页和精听页共用这个字段 | 真代码里没有语言档位字段（只有 `subGranularity` 的逐句/章节分组，两者不是一回事） |
| 3 | 听法档位数 | **6 档**：顺序播放 / 列表循环 / 单句循环 / 章节循环 / 逐句暂停 / AB 复读。`NOTES.md:20` 写"5 种"是笔误，以原型 HTML 的 `LISTEN` 数组为准 | spec 第 281 行列的是 6 档，原型 HTML 也确实是 6 档 |
| 4 | "切什么"与听法解耦 | `skipNext/skipPrev` **不再读 `loopMode`**，只读 `settings.skipMode`（`sentence / chapter / lesson`）。现有 `if (settings.loopMode == "chapter") nextChapter()`（`PlaybackService.kt` 的 `skipNext/skipPrev`）必须删掉，改成 `skipMode == "chapter"`。新增 `skipMode = "chapter"` 的取值与归一化 | 新交互要求"切什么"由粒度 chip 单独控制；旧代码把切章绑在章节循环上，不拆开就无法实现三档 |
| 5 | `loopMode` 的真实取值 | 代码里是 `off / sentence / chapter / queue`（`PlaybackService.kt` 判断 `"chapter"`）；`Store.kt:28` 注释写 `lesson` 是错的，顺手改注释。**听法映射用 `chapter`，不要用 `lesson`** | 与 `skipMode` 的 `lesson` 容易混：`skipMode` 才是 `sentence / lesson` |
| 6 | 迷你条手势落点 | `pointerInput` 挂在**文本区 `Column(Modifier.weight(1f))`**；`graphicsLayer { translationX = dragX * 0.08f }` 作用于**整条 Row**。拖动不触发打开播放页，普通点击仍打开。阈值 `64.dp.toPx()`，判定复用 `resolveLessonSwipe` | spec 3.2 同时写了"文本区挂手势"和"整条跟手"，两者不矛盾：事件挂文本区，视觉位移挂整条 |
| 7 | 反馈里的 "R 开头日志编号" | **提交时现场调用 `RemoteLog.newReportId()`**（`RemoteLog.kt:183-185`，形如 `R20261209-223510-123`）写进诊断 JSON；不新增"最近一次日志编号"的持久化字段。反馈自身 id 仍是 `fb-<epochMillis>` | 真代码只有生成函数，没有 lastReport 存储；不要为这句话新增状态字段 |
| 8 | Store 新字段改几处 | **一次性加齐**（包括队列字段），只改一轮 `StoreState` → `parse` 读取 → `parse` 的 `return StoreState(...)` → `toJson`。不要按 spec 分阶段改两遍 | 漏掉 `return StoreState(...)` 那处会静默丢数据 |
| 9 | 教材"不再显示" | 内置课程用现有 `settings.hiddenBuiltIn`（目前只覆盖内置第一册），导入课程用 `registry.remove(courseId)`；**不要新造字段**。多内置课的逐课隐藏不在本轮范围 | spec 5.1 要求复用现有机制 |

---

## 2. 数据契约（先把这节落到代码，再写 UI）

### 2.1 新增字段总表

`Settings`（`data/store/Store.kt:18-45`）新增：

| 字段 | 类型 | 默认值 | JSON key（在 `settings` 对象内） |
|---|---|---|---|
| `recentRange` | `String` | `"yesterday"` | `recentRange` |
| `subtitleDisplay` | `String` | `"both"` | `subtitleDisplay` |

`StoreState`（`data/store/Store.kt:119-137`）新增：

| 字段 | 类型 | 默认值 | JSON key（顶层） |
|---|---|---|---|
| `playlistProgress` | `Map<String, Map<String, Int>>` | `emptyMap()` | `playlistProgress` |
| `history` | `List<HistoryEntry>` | `emptyList()` | `history` |
| `recentHidden` | `Set<String>` | `emptySet()` | `recentHidden` |
| `feedbacks` | `List<Feedback>` | `emptyList()` | `feedbacks` |
| `queueRefs` | `List<Ref>` | `emptyList()` | `queueRefs` |
| `queueStages` | `List<Int>` | `emptyList()` | `queueStages` |
| `queuePos` | `Int` | `-1` | `queuePos` |
| `queueLabel` | `String` | `""` | `queueLabel` |
| `queueScope` | `String` | `"learn"` | `queueScope` |

配套数据类（放在 `Store.kt` 里，`Ref` 旁边）：

```kotlin
data class HistoryEntry(val courseId: String, val unitId: String, val at: Long)
data class Feedback(
    val id: String,              // "fb-<epochMillis>"
    val text: String,
    val contact: String = "",
    val withDiag: Boolean = true,
    val status: String = "draft", // draft | pending | sent | read | resolved
    val createdAt: Long = 0L,
    val updatedAt: Long = 0L,
    val reply: String = ""
)
```

### 2.2 `lingua-state.json` 新增部分（key 必须一字不差）

```json
{
  "settings": {
    "recentRange": "yesterday",
    "subtitleDisplay": "both"
  },
  "playlistProgress": {
    "pl-1765300000000": { "nce1|u006": 12 },
    "pl:course-nce1":   { "nce1|u007": 3 }
  },
  "history": [
    { "courseId": "nce1", "unitId": "u006", "at": 1765300000000 }
  ],
  "recentHidden": ["nce1|u003"],
  "feedbacks": [
    {
      "id": "fb-1765300000000",
      "text": "第 12 句字幕对不上",
      "contact": "",
      "withDiag": true,
      "status": "sent",
      "createdAt": 1765300000000,
      "updatedAt": 1765300001000,
      "reply": ""
    }
  ],
  "queueRefs": [ { "u": "u006", "s": -1, "c": "nce1" } ],
  "queueStages": [0],
  "queuePos": 0,
  "queueLabel": "今日学习",
  "queueScope": "learn"
}
```

- `Ref` 序列化复用现成的 `refJson(ref)` / `refFrom(o, fallbackCourse)`（`Store.kt:267-275`），键是 `u / s / c`，**不要新造字段**。
- `playlistProgress` 的外层 key 原样保存 `learn` 之外的 scope：`pl:<播单id>`；内层 key 固定 `"courseId|unitId"`。
- 旧文件没有这些 key 时必须全部回退到上表默认值，App 不能崩。

### 2.3 `parse()` / `toJson()` 的四处改动（漏一处就重启丢数据）

1. `StoreState` 数据类加字段（2.1）。
2. `Store.kt:172-265` 的 `parse()`：读取新 key；**并在 `:250-264` 的 `return StoreState(...)` 构造调用里补上全部新参数**（最容易漏）。
3. `Store.kt:315-360` 的 `toJson()`：`o.put(...)` 写出全部新 key。
4. `ProgressSync` **本轮不改**：`merge()` 结尾 `st.copy(...)` 只重写它列出的字段，新字段沿用本地值，commit 时全量写回；服务端也会丢弃未知顶层 key。

降低出错概率：`parse()` / `toJson()` 都是私有方法且 `Store(ctx: Context)` 需要上下文，纯 JVM 测不了。把每个新字段的读写抽成 `internal` 顶层函数，例如：

```kotlin
internal fun readPlaylistProgress(o: JSONObject): Map<String, Map<String, Int>>
internal fun writePlaylistProgress(o: JSONObject, v: Map<String, Map<String, Int>>)
internal fun readHistory(o: JSONObject): List<HistoryEntry>
internal fun writeHistory(o: JSONObject, v: List<HistoryEntry>)
internal fun readFeedbacks(o: JSONObject): List<Feedback>
internal fun writeFeedbacks(o: JSONObject, v: List<Feedback>)
internal fun readQueueRefs(o: JSONObject): List<Ref>
internal fun writeQueueRefs(o: JSONObject, v: List<Ref>)
```

`parse()` / `toJson()` 只调这些函数；单测直接调这些函数做往返。

顺手做一项低风险改进：`commit()`（`:362-369`）改成写 `lingua-state.json.tmp` 再 `rename` 覆盖，避免写一半被杀损坏整个文件。**只做这一项，不要顺手重构别的。**

### 2.4 进度 scope 路由

| scope | 写法 | 读法 | 谁用 |
|---|---|---|---|
| `learn` | `store.setLast(unitId, seg, courseId)` | `lastUnitId / lastCourseId / lastSeg` | 今日学习、继续学习、教材页直接点、最近播放播单（只读镜像） |
| `pl:<id>` | `store.setPlaylistProgress(id, courseId, unitId, seg)` | `store.playlistProgress(id, courseId, unitId)` | 自建播单、教材播单（`pl:course-<courseId>`） |

起播位置选取（抽成纯函数便于单测，例如 `resolveStartSeg(ref, scope, learn, playlistProgress)`）：

```
ref.seg >= 0                  → 用 ref.seg
ref.seg < 0 且 scope == learn → lastCourseId/lastUnitId 与当前一致时用 lastSeg，否则 0
ref.seg < 0 且 scope 是 pl:*  → 用该播单记录的 seg，没有记录就 0（不继承 learn）
```

- `completed` / `Plan.done` 仍是全局：播单里播完不改计划。
- 播单进度为空时不继承学习进度；UI 另给"改从学习进度继续"入口（见任务 E4）。

### 2.5 播放状态新增字段

`PlaybackBus.kt` 的 `PlayState`（`:12-43`）新增：

```kotlin
val playScope: String = "learn",        // learn | pl:<id>
val playScopeLabel: String = "",        // 今日学习 / 继续学习 / 播单「XXX」
val boundary: String? = null            // null | "first" | "last"
```

`QueueState`（`:49-55`）新增：

```kotlin
val invalid: Map<Int, String> = emptyMap(), // 下标 -> 课程已移除 / 课程包里没有这一课 / 没有可用音频
val retry: Set<Int> = emptySet()            // 超时被跳过的下标，UI 标"稍后重试"
```

### 2.6 失效与加载超时状态机

常量 `LOAD_TIMEOUT_MS = 10_000L`。`startPlayback` 记录 `loadStartedAtMs = SystemClock.elapsedRealtime()`；ticker（200ms 一拍）里判断 `buffering && nowMs - loadStartedAtMs > LOAD_TIMEOUT_MS`。

| 触发 | 手动点某条 | 自动推进到下一条 |
|---|---|---|
| 确定性失效（课程包/单元/音轨缺失） | 置灰 + `invalid[i] = 原因`，给「重试 / 跳过」，不自动跳 | 写 `invalid[i]`，`publishQueue()` 后 `advanceToNextValid()` |
| 加载超时 / `onPlayerError` 换轨仍失败 | `patch error`，给「重试 / 跳过」，不自动跳 | 写 `retry += i`，`publishQueue()` 后跳下一条，`stallCount++` |
| `stallCount >= 3` | — | 停止，`error = "连续 3 条都加载不出来，已停在「<课名>」。先确认网络或把这几课缓存下来。"`，`stallCount = 0` |
| 任一条真正起播（`buffering=false && isPlaying`） | `stallCount = 0` | `stallCount = 0` |

- 失效判断用现成工具：`AppGraph.registry.get(courseId)`、`registry.unitOf(courseId, unitId)`、`CourseHolder.trackOf(unit, variant)`、`AppGraph.cache.isUnitCached(courseId, unit)`。
- `playQueueAt` 改推进时**必须先 `publishQueue()` 再起播**，否则 UI 显示错位。
- `queuePos` 只在 `generation` / `request` 校验通过的地方改（`:403`）；不要在 `startPlayback` 的协程里直接改。

### 2.7 听法面板：6 档映射与互斥

| 档位（显示名） | 底层状态 | 说明 |
|---|---|---|
| 顺序播放 | `loopMode = "off"`、`sentenceMode = false`、清 AB | 播完进入队列下一条 |
| 列表循环 | `loopMode = "queue"` | 播完最后一条回第一条；**这一档存在时不显示边界条** |
| 单句循环 | `loopMode = "sentence"`、`sentenceMode = false` | 还有 `sentenceRepeat` 遍数设置 |
| 章节循环 | `loopMode = "chapter"`、`sentenceMode = false` | 按大章重复 |
| 逐句暂停 | `loopMode = "off"`、`sentenceMode = true` | 每句播完停在本句开头 |
| AB 复读 | `abStartMs >= 0 && abEndMs > abStartMs`，其余听法清 AB | 用现有 `setAbRange/clearAbRange` |

互斥规则：一次只开一种；选新档时清掉其他档的状态（参考原型 `setListen()`），toast 文案 `已切到「<新档>」，自动关闭「<旧档>」`。面板底部保留"每句/每章听几遍"（`sentenceRepeat`）。

### 2.8 意见反馈 API 契约（Hub）

鉴权 `_token_ok`（`backend/hub/http.py:679-685`）**定义了但没有任何调用点**，按"无鉴权"实现，不要假设有身份。Hub 是 `ThreadingHTTPServer`，读写文件要加进程内 `threading.Lock()`。

**POST `/api/feedback`**

```json
{
  "id": "fb-1765300000000",
  "text": "第 12 句字幕对不上",
  "contact": "",
  "withDiag": true,
  "status": "sent",
  "createdAt": 1765300000000,
  "updatedAt": 1765300001000,
  "reply": "",
  "diag": {
    "appVersion": "1.2.3",
    "versionCode": 22,
    "device": "Pixel 7",
    "android": "14",
    "screen": "Player",
    "playing": "nce1|u006",
    "reportId": "R20261209-223510-123"
  }
}
```

响应：`{"ok": true, "id": "...", "status": "sent", "reply": "", "item": {...}}`。
幂等：按客户端 `id` 查 `cfg.logs/feedback.jsonl`，已存在就**原样返回旧记录、不追加**。禁止携带字幕正文和文件名列表。

**GET `/api/feedback?since=<ms>&status=<s>&limit=<n>&offset=<n>`**
响应：`{"items": [...], "total": n}`；`since` 按 `updatedAt >= since` 过滤。

**PATCH `/api/feedback/(?P<id>[^/]+)`**
请求：`{"status": "read|resolved", "reply": "...", "updatedAt": <ms>}`；响应单个 `item`。
实现：读全文件 → 改目标行 → 重写整文件（加锁）。


## 3. 施工任务（按依赖顺序做，不要跳）

标记约定：□ 未开始。每个任务做完就在本文打勾，并把验收结果记在任务末尾。

### A 组 · 数据层（对应 spec 阶段 1，必须先做完）

| # | 文件 | 动作 | 完成标准 |
|---|---|---|---|
| A1 | `data/store/Store.kt` | 按 2.1 加数据类与字段；按 2.3 抽 `internal` 读写函数 | 编译通过；`StoreState` 字段全部有默认值 |
| A2 | `data/store/Store.kt` | 改 `parse()` 读取块 + `return StoreState(...)` 构造 + `toJson()`；`settings` 内加 `recentRange/subtitleDisplay` | 2.2 的 JSON 例子写进临时文件后启动，所有字段值能读回 |
| A3 | `data/store/Store.kt` | 加写接口：`setPlaylistProgress / playlistProgress / clearPlaylistProgress / touchHistory / hideFromRecent / unhideFromRecent / clearRecent / saveFeedback / deleteFeedback`；全部走 `mutate`。`touchHistory` 先删同 `courseId|unitId` 再插队首，截断 200；反馈最多 200 条 | 接口签名与 spec 1.4 一致 |
| A4 | `data/store/Store.kt` | `commit()` 改 tmp + rename | 手动强杀进程后 `lingua-state.json` 仍是合法 JSON |
| A5 | `app/src/test/java/com/lingua/app/StoreJsonTest.kt`（新增） | 按第 4 节写纯 JVM 单测 | `./gradlew :app:testDebugUnitTest` 全绿 |

### B 组 · 播放服务（对应 spec 阶段 2）

| # | 文件 | 动作 | 完成标准 |
|---|---|---|---|
| B1 | `player/PlaybackService.kt` | 加 `playScope`；`setQueue(refs, startIndex, label, scope="learn")`、`setPlanQueue(tasks, startIndex, scope="learn")` 赋值；`playFrom()` 重置为 `learn`；`playPlanTask`（`:753`）也要带 scope | 全局搜索 `setLast(` 只剩 `writeProgress()` 一处调用 |
| B2 | `player/PlaybackService.kt` | 加 `writeProgress(unitId, seg, courseId)`：`learn` → `setLast`，`pl:*` → `setPlaylistProgress`；替换 `:390 / :551 / :1495` 三个写入点 | 播单播放不改 `lastSeg` |
| B3 | `player/PlaybackService.kt` | 抽 `resolveStartSeg(...)`；`playQueueAt` 按 2.4 取起点；`ref.seg == -1` 不再当 0 | 今日学习从上次那句开始，播单从播单进度开始 |
| B4 | `player/PlaybackBus.kt` + `PlaybackService.kt` | 加 `playScope/playScopeLabel/boundary`，在 `startPlayback` 的 `emit` 里带上 | 播放页顶栏显示"进度来源" |
| B5 | `player/PlaybackBus.kt` + `PlaybackService.kt` | 加 `invalid/retry`；`setPlanQueue` 也做失效过滤但保留置灰项；`playQueueAt` 失败按 2.6 推进；实现 `LOAD_TIMEOUT_MS` 与 `stallCount` | 失效项不卡死；断网测试 10 秒跳过、3 条停下 |
| B6 | `player/PlaybackService.kt` | `jumpLesson/skipNext/skipPrev` 越界时 `patch boundary`；成功跳转清 null；新增 `restartQueue()/restartCourse()`；`loopMode=="queue"` 时不显示边界 | 最后一条出现边界条，不静默回绕 |
| B7 | `data/store/Store.kt` + `player/PlaybackService.kt` | 队列落盘：`publishQueue()` 里 `store.mutate` 写 `queueRefs/queueStages/queuePos/queueLabel/queueScope`；`onCreate` 的 `AppGraph.init` 后 `restoreQueue()`（不自动起播）；`clearQueue/stopPlayback` 清盘 | 杀进程重开，播放列表还在、位置不变 |
| B8 | `player/PlaybackService.kt` | 抽 `flushPending()`：`pendingMs > 0` 时 `store.addSeconds(pendingMs/1000)` + `writeProgress` + 清零；在 `pause/stopPlayback/onTaskRemoved/onDestroy` 和 ticker 的非播放分支调用 | 听 5 秒暂停，学习时长增加 |

### C 组 · 播放页与迷你条（对应 spec 阶段 3）

| # | 文件 | 动作 | 完成标准 |
|---|---|---|---|
| C1 | `data/store/Store.kt` 归一化 + `player/PlaybackService.kt` + `ui/screens/PlayerScreen.kt` | `skipMode` 支持 `sentence/chapter/lesson`；删掉 `skipNext/skipPrev` 里读 `loopMode` 判断切章的分支，改读 `skipMode` | 「切：章」时按钮切章、「切：课」时切课，与听法无关 |
| C2 | `ui/screens/PlayerScreen.kt:1064-1121` | 工具行改四格：队列（常显）/ 倍速 / 收藏 / 更多；删工具行重复章节入口；队列 chip 从顶栏挪到工具行第一格，文案 `队列 2/5` | 工具行四格、章节只有顶栏一处 |
| C3 | `ui/screens/PlayerScreen.kt:560-581` | 字幕列表头的二档粒度切换挪到传输键下方，改三档 chip `上一首/下一首切：句`（点击循环句→章→课），写 `skipMode` | 三档可见、点击后按钮语义随之变化 |
| C4 | `ui/screens/PlayerScreen.kt` | 新增"听法"面板（按 2.7 六档 + `sentenceRepeat`），替换 `LoopDialog` / `RepeatDialog` / AB 独立入口；字幕显示按**第 1 节裁决 1/2** 放进"更多"作为一行 | 更多里是行样式 `字幕显示 · 中英 ›`，不是分段控件 |
| C5 | `ui/screens/PlayerScreen.kt` | 顶栏追加 `进度来源：<playScopeLabel> · 第 N 句`；`boundary != null` 显示边界条（回到第一条 / 打开播放列表）；`buffering && segments.isEmpty()` 显示加载条（手动播放附重试/跳过） | 三种状态都能在界面上看到 |
| C6 | `ui/screens/PlayerScreen.kt` + `ui/components/MiniPlayer.kt` | `QueueDialog` 支持置灰/稍后重试/提示/移出；MiniPlayer 按裁决 6 加手势；首次提示只出现一次（内存状态即可） | 迷你条左滑切曲且不误开播放页，点一下仍进播放页 |

### D 组 · 首页与计划（对应 spec 阶段 4）

| # | 文件 | 动作 | 完成标准 |
|---|---|---|---|
| D1 | `data/plan/PlanEngine.kt` | `PlanStats` 加 `deferred: List<PlanTask>`；`stats()` 只改统计：`todayTasks = overdue + todayTasks` 按 `(date, stage)` 升序，超过 `plan.maxDaily` 截断，多余进 `deferred`；**不动 `build()`**，复习日期仍按首学日 | 三个单测用例通过（见第 4 节） |
| D2 | `ui/screens/HomeScreen.kt:196-324` | `PlanTodayCard` 外层 `Column` 加 `clickable`（`setPlanQueue(tasks, start)` + `nav.openPlayer()`）；删"开始今日学习"按钮；"计划详情"缩成右下独立小按钮；加两行说明文字；`start` 跳过失效项 | 点卡片任意位置进播放；点详情不触发播放 |
| D3 | `ui/screens/PlanScreen.kt` | 删积压区（`:181-201`）与 `showOverdue`（`:75`）；任务行标来源"补 X 月 X 日"；有 `deferred` 显示"还有 N 项顺延到明天"；首页与计划页都用合并后的 `todayTasks` | 漏学一天后今天的队列里有补听项，数量不超 `maxDaily` |

### E 组 · 播单三类型（对应 spec 阶段 5）

| # | 文件 | 动作 | 完成标准 |
|---|---|---|---|
| E1 | `ui/AppRoot.kt` + `ui/screens/PlaylistScreen.kt` | 三类播单：最近播放（`history` 来源，scope `learn`）、教材（`registry.all()` 动态生成，scope `pl:course-<id>`，不落盘）、自建（`StoreState.playlists`，scope `pl:<id>`）；页面只显示播单卡片 | 三区都在，教材卡不落盘且随课程包更新 |
| E2 | `ui/AppRoot.kt:97-144` + 新 `ui/screens/PlaylistDetailScreen.kt` | 仿 `importIntent` 在 `NavState` 存当前播单 id；`Screen` 加 `PlaylistDetail`；`nav.go/back` 分发；`rootTab()` 归 `Playlist` | 点卡片展开详情，返回栈正常 |
| E3 | `ui/screens/PlaylistScreen.kt` | 卡片显示名称/类型/条数/已听进度/上次播放；正在播的卡加徽标+描边（判断 `playScope` 是否 `pl:<id>`）；点播放键立即从该播单进度播；长按管理；接上 `Store.removeFromPlaylist` 单项删除 | 从播单甲听同课不影响学习进度 |
| E4 | 新 `ui/screens/PlaylistDetailScreen.kt` | 最近播放：范围选择读写 `recentRange`（"昨日"=今天+昨天）、单条 ✕ 写 `recentHidden`、清空、5 秒撤销（内存保存上一份）、不写学习记录；教材：单元列表+搜索+筛选、双进度、"改从学习进度继续"；自建：条目+✕ | 隐藏/清空/撤销生效，学习记录不动 |

### F 组 · 底部 4 tab（对应 spec 阶段 6）

| # | 文件 | 动作 | 完成标准 |
|---|---|---|---|
| F1 | `ui/AppRoot.kt:164-178` | `TABS` 去掉 `Library`；`rootTab()` 把 `Library/Import/PlaylistDetail → Playlist`、`Feedback* → Profile` | 底部 4 tab；进管理教材时"播单"保持高亮 |
| F2 | `ui/screens/LibraryScreen.kt`、`HomeScreen.kt:407-411`、`PlayerScreen.kt:1315-1318` | `Screen.Library` 保留为"管理教材"；播单页齿轮 + 我的页加入口；原跳 `Library` 的地方改开教材播单详情 | 首页课程卡/播放页标题进的是单元列表，不是管理页 |
| F3 | `ui/screens/Profile` 相关 | 我的页补 App 更新、存储空间入口 | 两个入口可点 |

### G 组 · 意见反馈（对应 spec 阶段 7）

| # | 文件 | 动作 | 完成标准 |
|---|---|---|---|
| G1 | 新 `data/net/FeedbackApi.kt` | 照 `RemoteLog.kt:189-232` 的 POST 范式（8s 连接/30s 读）和 `AppUpdate.kt:49-104` 的 GET+`Result<T>` 范式，`LanClient.baseUrl(host, port)` 拼地址；实现 2.8 的 POST/GET/PATCH | 断网返回失败不抛崩；超时可预期 |
| G2 | 新 `ui/screens/FeedbackScreen.kt`、`FeedbackEditScreen.kt` | 列表（状态徽标/摘要/点开可改/可删）+ 编辑（文本/联系方式/附带诊断开关默认开）；`Screen` 加两个值并接导航 | 草稿、待提交、已提交三态可见 |
| G3 | `ui/AppRoot.kt:193-200` | 在"进前台一次 + 每 5 分钟"循环里并入反馈：先提交 `pending`（按顺序），再 GET 拉回状态/`reply` 写回本地；连不上时列表顶部显示横幅 | 断网写→待提交；恢复网络→自动已提交，不需再点 |
| G4 | `backend/hub/routes.py`、`backend/hub/api_legacy.py`、`backend/tests/test_routes.py` | 按 2.8 注册三行路由、实现三个 action（写 `cfg.logs/feedback.jsonl`、按 id 幂等、加锁）；补路径断言 | Hub 测试通过，`GET /api/feedback` 能拉到历史 |

### H 组 · P2 闭环缺口（对应 spec 阶段 8）

按 spec 阶段 8 表格 1→13 顺序做。**每一项都要"有文案或跳转结果"才算完成**，不能只改状态：

- 1 教材页两个入口统一进播放页（`LibraryScreen.kt:455-466,511-524`）
- 2 课程包覆盖前二次确认，说明进度保留、缓存重下（`CourseRegistry.kt:401-409`）
- 3 缓存页"清理全部"确认框写清范围和总量（`CacheScreen.kt:107-109,216-239`）
- 4 禁止删除正在播放课的缓存并说明（`CacheScreen.kt:196-207`）
- 5 "关于内容"加"恢复内置课程"（`CourseRegistry.kt:345-350`）
- 6 播单单项删除（E3 已完成）
- 7 同步时补回本地新增收藏；首页/我的显示上次同步时间（`ProgressSync.kt:300-336`）
- 8 修计划页文案或实现（改参数会重算历史日期）
- 9 听法互斥 toast（C4 已完成）
- 10 AB 被清除时给 toast
- 11 章节跳转越界/无时间轴给提示
- 12 改音轨前提示会打断播放
- 13 导入成功后跳教材播单详情或给明确下一步（`ImportScreen.kt:124`）

---

## 4. 单测清单（纯 JVM，无需模拟器）

现有范式：`app/src/test/java/com/lingua/app/PlanEngineTest.kt`（`assertEquals` + 数据构造）、`PlayerInteractionTest.kt`（反引号函数名 + 纯函数断言）。

| 文件 | 必测用例 |
|---|---|
| 新增 `StoreJsonTest.kt` | 四个新字段读→写→读往返；旧 JSON（无新 key）回退默认值；`touchHistory` 同课去重且新记录在前；历史超过 200 截断；`recentHidden` 增删；`saveFeedback` 超过 200 截断；队列 `Ref` 往返（`u/s/c`） |
| 新增 `PlaybackProgressTest.kt` | `resolveStartSeg`：`ref.seg>=0` 优先；`learn` 同课用 `lastSeg`、不同课用 0；`pl:*` 用播单进度、无记录用 0 且不继承 `learn` |
| 扩充 `PlanEngineTest.kt` | 昨天没学 → 今天清单 = 昨天未完成 + 今天新排；合并超 `maxDaily` → 只留 `maxDaily`，其余进 `deferred`；已完成项不在 `todayTasks` |
| 扩充 `PlayerInteractionTest.kt` | `resolveLessonSwipe` 现有用例保留；新增"切什么"路由的纯函数（若抽出 `resolveSkipTarget`）三档断言 |
| `backend/tests/test_routes.py` | 三条 `/api/feedback` 路径必须匹配到对应 action；POST 重复 id 返回原记录不追加 |

---

## 5. 每阶段收工检查

```bash
# Android（仓库根目录执行）
./gradlew :app:testDebugUnitTest
./gradlew :app:assembleDebug

# Hub 反馈接口（阶段 G 完成后）
python -m pytest backend/tests/test_routes.py -q
```

手工回归清单（每组做完都过一遍）：

- [ ] 播一课 → 杀进程 → 重开，进度仍在；学习时长不丢
- [ ] 播单听同课后，"继续学习"仍回到学习进度
- [ ] 队列失效项置灰且能自动跳过，手动点给重试/跳过
- [ ] 断网未缓存：10 秒跳过、连续 3 条停下
- [ ] 最后一课出现边界条；列表循环档不出现
- [ ] 「切：句/章/课」控制按钮；迷你条和歌词区滑动始终切曲
- [ ] 整张计划卡可点；补听项进入今天的队列且不超 `maxDaily`
- [ ] 播单页三区、正在播徽标、教材双进度、最近播放撤销
- [ ] 底部 4 tab，管理教材高亮正确
- [ ] 断网写反馈 → 待提交；恢复网络 → 自动提交并拉回答复
- [ ] logcat 无新增报错

---

## 6. 禁止事项与回退

- 资源站端口固定 **31366**，绝不用 8080；访问地址 `http://langsync.local:31366/web/`。
- 打 APK **只能** `python pack-app.py --notes "本次更新说明"`；不要手改 `version.json`，不要只改源码不构建。
- 不要 `taskkill /IM python.exe /F`；不要用宽泛杀进程。
- 不引入外部词典 / 音频 / 第三方教材资源。
- 没有明确要求就**不要创建 Git 提交**。
- 不要改 `ProgressSync.merge` 的字段归属；不要把播单进度塞进 `learn`。
- 原型是一次性产物，**不要合进 App**。
- 出问题回退顺序：先删掉本轮新增字段的写调用（保留字段，旧文件仍可读）→ 用备份的 `lingua-state.json` 覆盖 → 重新 `assembleDebug`。不要删原 MP3 或 `*.exact.m4a`。

## 7. 交付

全部验收通过后，在仓库根目录执行：

```bash
python pack-app.py --notes "交互改版：播放页方案B、播单三类型与进度分份、首页整卡、意见反馈"
```

然后按固定口径回复用户：给出新版本号，让用户**完全退出 Lingua 再打开（或在关于页检查更新）；否则用手机浏览器打开 `http://langsync.local:31366/app/app-release.apk` 覆盖安装，数据保留**。
