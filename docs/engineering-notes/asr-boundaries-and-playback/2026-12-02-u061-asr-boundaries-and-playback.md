# u061 ASR 边界对齐、三端 seek 与智能合并同句

- 日期：2026-12-02
- 工作区：`C:\Users\<user>\workspaces\langua`
- 样本：`http://langsync.local:31366/studio/?sid=cbe&uid=u061`
- 文档状态：本轮经验落盘；三端修复与能量对齐已落地，ASR 参数上浮见第 11 节
- 安全边界：实验期间未覆盖线上 u061 字幕/课程文件，未调用 Studio 保存/发布接口，未创建 Git 提交

---

## 0. 结论速查

1. **继续调 ASR 参数已经接近天花板。** 当前最均衡的识别参数仍是 `large-v3` + VAD `2000/400ms` + `log_prob_threshold=-0.9`。
2. **句界提升来自后处理，而不是换模型。** 词级二次切句 + 音频能量谷值对齐，比单纯调 VAD/beam 更有效。
3. **“点句子听到上一句尾巴”多数不是文本错，而是播放 seek 竞态。** 三端都有类似设计缺陷，只是防护程度不同。
4. **后端 Range 不是瓶颈。** Hub、Studio media、旧 API 都返回 `206` 和 `Accept-Ranges: bytes`。
5. **Whisper 词级时间戳不是采样级精确。** `Josie?/Yes` 案例中，模型边界 `36.16s`，真实能量谷在 `36.185s`，约 25ms 误差即可产生明显串音。
6. **“智能合并同句”可用。** 真实调用 `deepseek-v4.1-flash-economy` 成功；整节 82 句合并为 70 句，用户举的 9/10 句被正确合并。
7. **不要只看 WER/MAE 判断合并效果。** 当前参考字幕 v11 本身把 9/10 拆开，因此按 v11 评分时合并版指标必然下降，应按语义和试听判断。

---

## 1. 环境与关键路径

### 1.1 实验目录

```text
data/asr_timestamp_lab/u061/
```

重要文件：

| 文件 | 用途 |
|---|---|
| `u061.wav` | 16kHz mono PCM16，逐样本对齐实验音频 |
| `reference.json` | 当前 v11 字幕，85 句，作为 ASR 参考而非绝对真值 |
| `current_rows.json` | 当前 Studio 行数据 |
| `round4/large_logprob09.raw.json` | 推荐识别结果，保留完整词级时间戳 |
| `segmentation/large_postsplit.*` | 词级二次切句结果 |
| `segmentation/large_snapped.*` | 音频能量对齐句界结果 |
| `segmentation/large_aimerge.*` | 大模型合并同句实验结果 |
| `compare_segments.html/.json` | 可播放对比页 |
| `serve_range.py` | 支持 Range 的本地静态服务 |

### 1.2 线上数据（本轮未改）

```text
data/courses/cbe/episodes/u061.json
data/courses/cbe/subtitles/u061.main.v11.591316c0.lrc
data/courses/cbe/media/t-audio.3e5d6ae9.mp3
```

### 1.3 生产代码（本轮落盘时未改，待修）

| 端 | 文件 | 问题 |
|---|---|---|
| 网页学习 | `lingua-web/js/player.js`、`app.js` | `seekTo()` 后立刻 `play()`，无 `seeked` |
| Studio | `lrc-studio/web/app.js` | `currentTime = start` 后立刻 `play()`，无落位确认 |
| App | `lingua-android/.../PlaybackService.kt` | `seekTo` 后立刻 `play()`，且有 `replaceMediaItem` 补偿风险 |
| ASR 边界 | `lrc-studio/lrcstudio/engine/align.py` | 只按 Whisper 词时间和标点切句，没有音频能量对齐 |

---

## 2. ASR 参数调优结论

### 2.1 推荐参数

```json
{
  "language": "en",
  "vad_filter": true,
  "vad_parameters": {
    "min_silence_duration_ms": 2000,
    "speech_pad_ms": 400
  },
  "beam_size": 5,
  "word_timestamps": true,
  "log_prob_threshold": -0.9
}
```

`condition_on_previous_text` 保持默认 `true`。

### 2.2 为什么不用更严格阈值

- `-0.8/-0.7` 能过滤广告前幻觉，但广告首句时间被错误提前约 8.85 秒。
- `-0.5` 句首 MAE 更低，但版权尾句漏字更多。
- `condition_on_previous_text=false` 文本 WER 更低，但第二轮碎句和跨句片段明显增加。

### 2.3 关键指标

| 版本 | 句数 | WER | 句首 MAE | 同句匹配 | 跨句片段 |
|---|---:|---:|---:|---:|---:|
| `large_logprob09` | 80 | 3.36% | 0.148s | 75/85 | 5 |
| 生产 VAD 300/100 | 81 | 2.34% | 1.060s | 43/85 | 18 |

结论：参数只能解决识别层问题，句界精度需要后处理。

---

## 3. 分句后处理经验

### 3.1 词级二次切句

入口脚本：

```text
data/asr_timestamp_lab/u061/post_split_lesson.py
```

两条规则：

1. `i know` 后接 `i / i'm / but / and / so` → 切开。
2. `oh yes` 后接从句，且 `yes` 的词概率 `<= 0.5` → 切开。

第二条的概率条件很关键：

- 104s 处 `yes` 概率 `0.739`，不切；参考也不切。
- 206s 处 `yes` 概率 `0.41`，切；参考确实切开。

结果：

| 版本 | 句数 | WER | 句首 MAE | 同句匹配 | 跨句片段 |
|---|---:|---:|---:|---:|---:|
| 基线 | 80 | 3.36% | 0.148s | 75 | 5 |
| 二次切句 | 82 | 3.36% | 0.131s | 79 | 3 |

### 3.2 音频能量谷值对齐句界

入口脚本：

```text
data/asr_timestamp_lab/u061/snap_boundaries.py
```

算法：

1. 用 `wave` 读取 16kHz mono PCM16。
2. 每 5ms 计算 RMS，得到能量包络。
3. 对每个句界 `next.start`，在 ±50ms 内找能量最低点。
4. 仅当谷值低于两侧 60ms 窗口最大值的 `0.5` 倍时才修正。
5. 修正量必须在 5–50ms 内，且不能破坏句子最短时长。
6. `next.start = 谷值时间`，`previous.end = 谷值时间 - 0.02`。

典型例子：

| 项 | 时间 |
|---|---:|
| Whisper `Josie?` end | 36.160s |
| Whisper `Yes` start | 36.160s |
| 实际能量谷 | 36.185s |
| 修正后 row 7 end | 36.165s |
| 修正后 row 8 start | 36.185s |

整节修正 46 处边界。

指标：

| 版本 | 句数 | WER | 句首 MAE | 同句匹配 | 跨句片段 |
|---|---:|---:|---:|---:|---:|
| 二次切句 | 82 | 3.36% | 0.131s | 79 | 3 |
| 能量对齐 | 82 | 3.36% | 0.145s | 79 | 3 |

解释：句首 MAE 相对参考略升，但听感边界更准。参考 v11 的编辑时间点不等于真实音频边界。

### 3.3 泛化要求

当前脚本硬编码了 `u061.wav`，只能算实验验证。正式修复必须：

- 接受任意 16kHz mono PCM16 WAV 路径。
- 作为 `align_whisper()` 的可选/默认后处理步骤。
- 不依赖 u061、cbe 或任何课程 ID。
- 对能量谷不明显、静音过长、边界过近的情况保持稳定。
- 有单元测试覆盖“有谷值才改”“无谷值不改”“不越界”“不改变文本”。

---

## 4. 播放器 seek 问题

### 4.1 对比页踩坑过程

现象：点击第 62 句，听到 `it into a film,but they did, and it's a great fi` 这类跨句碎片。

排查结论：

1. `rows.json` 文本完整，LRC/SRT/DOM 都正确。
2. `u061.wav` 与后端 MP3 互相关：偏移 0 秒，相关性 1.0。
3. 后端 MP3 虽返回 `206`，但 Chrome seek 落位不准。
4. 改用 WAV 后，普通 `python -m http.server` 不支持 Range，返回 `200`，浏览器无法跳到指定时间。
5. 用 `serve_range.py` 返回 `206`，并等待 `seeked` 后再 `play()`，问题解决。

验证：

- 第 62 句目标 `212.67s`，点击后 300ms 实测 `212.702s`。
- 第 71 句目标 `239.41s`，点击后实测 `239.42s`。

### 4.2 三端风险

| 端 | 风险 | 代码证据 |
|---|---|---|
| 网页学习 | 高 | `lingua-web/js/player.js:356-364` 只写 `currentTime`；`app.js:999-1006` 随后立刻 `play()`；`playRange()` 同样模式 |
| Studio | 中高 | `lrc-studio/web/app.js:616-624` `currentTime` + `stopAt` + `play()`，无 `seeked` |
| App | 中低 | `PlaybackService.kt:445-464` 有 `seekTargetMs` 轮询，但 `publishMetadata()` 的 `replaceMediaItem` 可能覆盖刚发出的 seek |

共同模式：

```text
seek → 立即 play → 句尾提前 stop
```

后端 Range 均正常：

- `backend/hub/transport.py:39-62`
- `lrc-studio/lrcstudio/engine/media.py:111-125`
- `backend/hub/api_legacy.py:297-330`

所以修复重点是前端同步，不是服务端。

---

## 5. 智能合并同句

### 5.1 功能位置

不是 Studio 工作台的本地合并按钮，而是 Hub 生成教材流水线的 `merge` 阶段。

调用链：

```text
backend/hub/admin/app.js:927-939
  → backend/hub/pipeline.py:153-177
  → lrcstudio/engine/ai.py:515-561 merge_sentences()
  → lrcstudio/engine/ai.py:347 chat()
  → lrcstudio/engine/ai.py:248 _request()
```

Prompt：

```text
只判断哪些相邻行原本属于同一个完整句子或不可拆分的意群，
禁止改写、删除、拆分、补充文字，禁止调整顺序。
只输出 JSON 数组，例如 [[0,1,2],[3],[4,5]]。
```

### 5.2 配置

配置来自：

```text
lrc-studio/ai_config.json
```

当前状态（2026-12-02 实验时点，非当前默认值；现行默认见 `lrcstudio/engine/ai.py`）：

- `provider = ark-plan`
- `baseUrl = https://ark.cn-beijing.volces.com/api/plan/v3`
- `model = deepseek-v4.1-flash-economy`（2026-12-18 起代码默认改为 `deepseek-v4.1-flash`）
- `apiKey` 非空；本文不记录明文
- 无环境变量参与 AI 调用
- 只依赖 Python 标准库 `urllib`

注意：`promptMerge` 无法通过设置面板持久化；实际使用内置 `PROMPT_MERGE`。

### 5.3 实测结果

离线测试：

- `test_ai_grouping.py`：8 项通过
- `backend/tests/test_pipeline.py`：14 项通过

真实调用：

- 目标例子：第 9、10 句被合并
- 整节：82 → 70 句
- 耗时：58.07 秒
- 合并组（0-based）：

```text
[2,3,4], [8,9], [11,12], [31,32], [33,34],
[40,41], [43,44], [49,50], [60,61], [64,65], [66,67]
```

其中 `[8,9]` 是用户举的第 9、10 句。

### 5.4 合并的时间处理

- `start` = 第一句 start
- `end` = 最后一句 end
- 文本直接拼接
- 不调用 `_redistribute`，不做词级时间重排
- `Sentence` 结构里没有词级时间戳字段

因此合并是语义层操作，不是时间对齐操作。

---

## 6. 验证与复现命令

### 6.1 实验室测试

```bash
PYTHONPATH="C:/Users/<user>/workspaces/langua/data/asr_timestamp_lab;C:/Users/<user>/workspaces/langua/data/asr_timestamp_lab/u061" \
python -m unittest discover -s "C:/Users/<user>/workspaces/langua/data/asr_timestamp_lab" -p "test_*.py" -v
```

### 6.2 AI 合并测试

```bash
PYTHONPATH="C:/Users/<user>/workspaces/langua/lrc-studio;C:/Users/<user>/workspaces/langua/.toolchain/py-deps" \
python -m unittest discover -s "C:/Users/<user>/workspaces/langua/lrc-studio/tests" -p "test_ai_grouping.py" -v
```

```bash
PYTHONPATH="C:/Users/<user>/workspaces/langua;C:/Users/<user>/workspaces/langua/backend;C:/Users/<user>/workspaces/langua/lrc-studio;C:/Users/<user>/workspaces/langua/.toolchain/py-deps" \
python -m unittest discover -s "C:/Users/<user>/workspaces/langua/backend/tests" -p "test_pipeline.py" -v
```

### 6.3 启动 Range 对比服务

```bash
python "C:/Users/<user>/workspaces/langua/data/asr_timestamp_lab/u061/serve_range.py"
```

打开：

```text
http://127.0.0.1:31367/compare_segments.html
```

### 6.4 重建对比页

```bash
python "C:/Users/<user>/workspaces/langua/data/asr_timestamp_lab/u061/build_compare.py" \
  --lab-dir "C:/Users/<user>/workspaces/langua/data/asr_timestamp_lab/u061" \
  --results-dir "C:/Users/<user>/workspaces/langua/data/asr_timestamp_lab/u061" \
  --versions "C:/Users/<user>/workspaces/langua/data/asr_timestamp_lab/u061/versions_segmentation.json" \
  --output "C:/Users/<user>/workspaces/langua/data/asr_timestamp_lab/u061/compare_segments.html" \
  --audio "http://127.0.0.1:31367/u061.wav"
```

---

## 7. 已知风险与经验教训

1. **参考字幕不是真值。** `reference.json` 是 v11 编辑结果，句界未必等于物理音频边界。
2. **WER 对分句不敏感。** 分句改动不改变词序列时 WER 不变，不能作为分句质量主指标。
3. **MAE 变差不等于听感变差。** 能量谷对齐会让 row.start 偏离参考编辑点，但消除串音。
4. **MP3 seek 有关键帧误差。** 即使服务端返回 `206`，浏览器 `currentTime` 也可能先到位、声音后到位。
5. **普通 `http.server` 不支持 Range。** 用它播放 WAV 会导致无法 seek，必须用 `serve_range.py` 或后端 media 接口。
6. **API Key 明文存配置。** 后续不要把它写进文档、日志或提交。
7. **合并后不要盲目覆盖线上。** 11 组合并里并非每组都一定正确，应先试听或人工确认。

---

## 8. 最终落地实现

### 8.1 网页学习端

文件：

- `lingua-web/js/player.js`
- `lingua-web/js/app.js`
- `lingua-web/tests/seek-play-race.test.js`

实现：

- `seekTo()` 返回 Promise，写 `currentTime` 后等待 `seeked`；10ms 内视为已落位；2000ms 超时兜底。
- 新增 `_seeking` / `_seekToken`；seek 期间 `tick()` 只清旧词高亮，不回算 `cur`，不触发句停/单句循环/A-B 判定。
- `jumpToSeg()`、`goTo()`、恢复进度、A-B、面板行、进度条等调用点改为等待落位后再播放。
- `playRange()` 等 seek 落位后才注册 `onTick`、启动计时器和 `play()`。
- 整课循环、句子导航等路径统一到新机制。

### 8.2 Studio 编辑器

文件：

- `lrc-studio/web/app.js`
- `lrc-studio/tests/test_row_seek.js`

实现：

- 新增 `pendingRowSeek`。
- `playRow()` 先 `pause()`，写 `currentTime`，等 `seeked`（或 2000ms 超时）后才设置 `stopAt` 并 `play()`。
- pending 期间 `timeupdate` 跳过 `stopAt` 暂停判断和 `syncCurRow()`。
- `audio.play()` Promise 已 catch。
- 波形 `seek()` 会取消尚未落位的试听 seek。

### 8.3 Android App

文件：

- `lingua-android/app/src/main/java/com/lingua/app/player/PlaybackService.kt`

实现：

- 新增 `SEEK_SETTLED_TOLERANCE_MS = 120L`、`SEEK_GUARD_MS = 2000L`。
- `playerListener` 新增 `onPositionDiscontinuity`，在 `DISCONTINUITY_REASON_SEEK` 且位置接近目标时清 pending 并执行挂起的 `play()`。
- `seekSafe(positionMs, playAfterSeek)` 先记录目标和超时，再 `seekTo`。
- `playSegment()` 先 `publishMetadata(force = true)` 再 seek；播放只在落位或超时后发生。
- `publishMetadata()` 在 pending 期间跳过 `replaceMediaItem`，避免按旧位置补偿覆盖目标。
- 整课循环、单句/逐段循环等路径统一到落位机制；ticker 容差从 400ms 收紧到 120ms。

### 8.4 通用音频能量边界对齐

文件：

- `lrc-studio/lrcstudio/engine/align.py`
- `lrc-studio/tests/test_boundary_snap.py`
- `data/asr_timestamp_lab/u061/snap_boundaries.py`（改为调用生产函数）

实现：

- 新增 `snap_sentence_boundaries(sentences, wav, ...)`。
- 只接受 16kHz mono PCM16 WAV；格式不符时安全跳过，不改变句子。
- 默认参数：5ms 窗口、±50ms 搜索、60ms 上下文、能量比 `<= 0.5`、句尾间隙 20ms。
- 默认集成到 `align_whisper()` 和 `align_audio(..., snap_boundaries=True)`，可显式关闭。
- 不绑定 u061、cbe 或任何课程 ID。
- 实验脚本与生产函数输出逐行一致（`rows_equal=True`）。

---

## 9. 最终验证

| 验证项 | 结果 |
|---|---|
| lrc-studio Python 测试 | 62 项通过 |
| backend 全量测试 | 130 项通过 |
| ASR lab 测试 | 6 项通过 |
| `node --test lingua-web/tests/*.test.js` | 243 项通过 |
| `node --check lrc-studio/web/app.js` | 通过 |
| `node lrc-studio/tests/test_row_seek.js` | `row seek behavior: ok` |
| `./gradlew --offline :app:compileDebugKotlin` | `BUILD SUCCESSFUL` |
| 生产边界对齐 vs u061 实验脚本 | `rows_equal=True` |

后端测试日志中出现一次临时目录清理的 `PermissionError`，但测试套件最终 `OK`，不是功能失败。

---

## 10. 仍需后续确认

1. 网页、Studio、App 的真机/真实浏览器人工试听未由本轮自动化替代；JS 行为测试和 Kotlin 编译已通过。
2. AI 合并的 11 组结果尚未人工逐组确认，不应直接覆盖线上字幕。
3. 生产版能量对齐已在 u061 与合成 WAV 上验证；建议在另一段真实录音上跑一次完整 ASR，确认泛化效果。
4. 未覆盖线上 u061 字幕，未调用 Studio 保存/发布接口，未创建 Git 提交。

---

## 11. 追加：ASR 参数上浮到生产（2026-12-02）

### 11.1 触发问题

只做能量边界对齐、不改识别参数时，用生产默认（VAD `300/100`、不传 `log_prob_threshold`）重识别，句首仍然不准。原因不是播放器：对比实验里两版参数的句首误差相差一个数量级。

| 版本 | 句数 | WER | 句首 MAE | 同句匹配 | 跨句片段 |
|---|---:|---:|---:|---:|---:|
| `large-v3` + VAD 2000/400 + `log_prob_threshold=-0.9` | 80 | 3.36% | 0.148s | 75/85 | 5 |
| 生产默认 VAD 300/100 | 81 | 2.34% | 1.060s | 43/85 | 18 |

能量对齐的搜索窗只有 ±50ms，只能修“Whisper 边界差了 20ms”这类误差；VAD 切分造成的整段起点偏移可达数秒，后处理无法补救。因此识别参数必须成为正式可配置项，不能只留在实验脚本里。

### 11.2 参数清单与默认值策略

补充根因：faster-whisper 1.2.1 的 `VadOptions` 默认值本来就是 `min_silence_duration_ms=2000`、`speech_pad_ms=400`。项目此前在 `align_whisper()` 里硬编码 `300/100`，等于主动把库默认值改激进（更容易断句、前后留白更少）。实验里的“推荐参数”本质上是恢复库默认，而不是特殊调参。

| 界面字段 | 请求字段 | 引擎参数 | 引擎默认（不破坏既有调用） | 后台弹窗预填 |
|---|---|---|---:|---:|
| VAD 最短静音 (ms) | `vadMinSilenceMs` | `vad_parameters.min_silence_duration_ms` | 300 | 2000 |
| VAD 语音填充 (ms) | `vadSpeechPadMs` | `vad_parameters.speech_pad_ms` | 100 | 400 |
| log_prob 阈值 | `logProbThreshold` | `log_prob_threshold` | 不传（faster-whisper 默认 `-1.0`） | -0.9 |
| 跨段上下文 | `conditionOnPreviousText` | `condition_on_previous_text` | `True` | `True` |

设计要点：

- 引擎默认保持旧值，Studio 手动对齐和未升级的 API 调用行为不变。
- 后台「生成教材」弹窗显式提交推荐值，勾选「重新识别字幕」后生效。
- 参数写进字幕版本的 `note`，可在版本列表里追溯这次用了什么参数。
- 参数只影响识别层；词级切句、碎片合并、能量对齐仍是独立后处理。

### 11.3 取值约束与风险

- VAD `2000ms` 适合停顿明显的课程/访谈。语速快、句间停顿不足 1 秒的录音应下调到 `500–1000ms`，否则会把多句并进一个 VAD 段。
- `log_prob_threshold` 越接近 0，越容易丢弃低置信片段。实验里 `-0.5` 明显增加版权尾句漏字，`-0.8/-0.7` 会把广告首句时间提前约 8.85 秒。
- `condition_on_previous_text=false` 文本 WER 更低，但碎句和跨句片段增多，默认保持 `true`。
- 这些参数只在「重新识别字幕」阶段生效；不选该阶段时提交它们没有副作用，但也不会有效果。

### 11.4 参数与后处理的分工

| 层级 | 决定什么 | 精度量级 |
|---|---|---|
| VAD / log_prob / 模型 | 句子切在哪、哪些片段被保留 | 0.1–10s |
| 词级时间戳 + 二次切句 | 句内词边界、同句合并 | 10–100ms |
| 音频能量谷值对齐 | 相邻句尾/句首的最终落点 | 5–50ms |

调参不能替代后处理，后处理也不能弥补错误切分；两边都要有，且都可在界面/API 上控制。

### 11.5 落地链路与验证

完整链路：

```text
管理台弹窗
  → POST /api/v1/series/{sid}/batch
  → api_v1._asr_options() 校验
  → pipeline_series / asr_series
  → asr_unit
  → studio.align(opts)
  → align_audio(...)
  → align_whisper(..., vad_min_silence_ms, vad_speech_pad_ms,
                     log_prob_threshold, condition_on_previous_text)
```

- 四项参数写入任务快照，任务中心参数表可见。
- 字幕版本 `note` 追加 `VAD 2000/400ms · log_prob -0.9`，可回查每次识别用的参数。
- 非法值直接返回 400；不传时保持 `300/100`、不传 `log_prob_threshold`、跨段上下文开启。
- Studio 手动对齐未改界面，仍用引擎默认值；服务端已支持 `vadMinSilenceMs` 等字段，后续加控件即可。
- 验证：lrc-studio 63 项、backend 136 项、管理台弹窗 JS 4 项全部通过；`node --check` 通过。
- 运行中的 Hub 已于 2026-12-02 20:39 重启加载新代码；`POST /api/v1/series/cbe/batch` 传 `vadMinSilenceMs=99999` 返回 400（“必须在 0 到 10000 之间”），说明校验已生效。
- 管理台实测（`http://langsync.local:31366/admin/#/s/cbe` → 生成教材）：ASR 设置显示 VAD `2000` / `400`、log_prob `-0.9`，跨段上下文、词级边界修正、合并明显残句均默认勾选。
- 当前安装的 faster-whisper 1.2.1 已确认支持 `log_prob_threshold`、`condition_on_previous_text` 与 `vad_parameters` 两个字段。
- 未验证：未用新参数重跑整条 u061 真实 ASR（会生成新字幕版本），实际听感需人工确认后再决定是否替换线上。

---

## 12. FunASR / SenseVoice 替换尝试（2026-12-02 晚）

### 12.1 环境与清理

- WhisperX 方案已放弃：本机无 NVIDIA GPU，且 pyannote 话者模型需要 HuggingFace 授权令牌。
- 已删除 `.tmp-whisperx`、`.tmp-torch` 等临时下载；全局 Python 未安装 whisperx / pyannote / torch。
- FunASR 使用独立 venv，避免与 faster-whisper 的 numpy / torch 冲突：

```text
.toolchain/funasr-venv/
  torch 2.5.1+cpu
  torchaudio 2.5.1+cpu
  funasr 1.4.29
  transformers 4.46.3
```

- 模型缓存：`~/.cache/modelscope/models/`（SenseVoiceSmall、cam++、fsmn-vad、punc）。
- FunASR 1.4.29 对英文 BPE tokenizer 有一个 `time_stamp_postprocessed` 未赋值 bug；已在 venv 内的
  `funasr/models/paraformer/model.py` 打最小补丁。重装 funasr 后需要重新打补丁。

### 12.2 接入方式

```text
管理台 ASR 设置 / Studio 字幕来源
  → backend="funasr"
  → align_funasr()
  → subprocess: .toolchain/funasr-venv/Scripts/python.exe funasr_worker.py
  → paraformer-en + ct-punc + fsmn-vad + cam++
```

- `funasr_worker.py` 把结果写入临时 JSON，避免日志/进度条污染 stdout。
- `pipeline_unit/series` 显式接收 `funasr_model`，不再复用 Whisper 的 `asr_model`。
- 默认模型 `paraformer-en`（英文专用，配 ct-punc），备选 `sensevoice`（中英日韩）/ `paraformer-zh`。
  初版默认 `sensevoice`，后按用户决定改为 `paraformer-en`；实测对比见 12.3。
- `Sentence` 新增可选 `speaker` 字段；LRC 文本保持原格式，话者写入同版本
  `subtitles/<uid>.<pid>.v<n>.<sha>.spk.json` 侧车文件，读取字幕时按行回填。
- 管理台与 Studio 已按用户决定改回默认 Whisper large-v3；FunASR + paraformer-en + 话者分离保留为可选，
  FunASR 参数在切到 FunASR 时显示。

### 12.3 u001 实测（394 秒，同一参考字幕）

| 引擎 | 句数 | WER | 句首 MAE | 跨句片段 | 耗时 |
|---|---:|---:|---:|---:|---:|
| Whisper large-v3（生产） | 92 | 0.59% | 0.036 s | 2 | 283.9 s |
| FunASR SenseVoice | 61 | 11.74% | 1.938 s | 35 | 91.4 s |
| FunASR paraformer-en | 49 | 9.66% | 3.026 s | 46 | 161.4 s |

- SenseVoice 速度最快，但英文漏词、断句和专有名词错误明显；paraformer-en 更慢且句界更差。
- 话者分离在 u001 上 59/61 句为 S1、只有 2 句 S2，未能稳定区分两位主持人；cam++ 只按 VAD 段聚类，
  段内换人无法识别。
- 结论：**FunASR 目前不适合替代英文课的生产 ASR**。若需要话者分离，建议保留 Whisper large-v3 识别，
  用 FunASR 只做 diarization，再按时间重叠把 speaker 映射到 Whisper 句子。

### 12.4 当前边界

- 未覆盖任何线上字幕；FunASR 已在 u001/u061 实验音频上验证（见 13）。
- 管理台/Studio 默认 Whisper large-v3；FunASR paraformer-en + 话者分离仍可选，ASR 设置里保留了“英文实测弱于 Whisper”的提示。
- 生产替换前必须先人工对比试听，并确认话者标签是否满足课程展示需求。

## 13. u001 / u061 同页方案对比（2026-12-02 夜）

### 13.1 产物与启动

- 脚本：`data/asr_timestamp_lab/run_funasr_lab.py`（跑 FunASR 并产出与 Whisper 实验同结构的行数据/指标）、
  `data/asr_timestamp_lab/build_unified_compare.py`（合成统一页）。
- 结果：`data/asr_timestamp_lab/{u001,u061}/funasr/funasr_{paraformer-en,sensevoice}.{json,rows.json}`；
  统一页：`data/asr_timestamp_lab/unified_compare.html` + `unified_compare.json`。
- 启动（必须支持 Range，普通 `http.server` 不能拖 WAV）：
  `python data/asr_timestamp_lab/u061/serve_range.py --port 31369 --root data/asr_timestamp_lab`
  → `http://127.0.0.1:31369/unified_compare.html`。
- 页面：单元下拉 u001/u061；方案下拉 Whisper Plan A/B(/C)、当前字幕、FunASR Plan A/B；左栏固定 Whisper 最佳基准，
  右栏为所选方案；点任意句按 `pause → seeked → play` 播该句并在 `end` 停，双栏随播放时间高亮。

### 13.2 指标（同一参考字幕，同一口径）

| 单元 | 方案 | 句数 | WER | 句首 MAE | 跨句片段 |
|---|---|---:|---:|---:|---:|
| u001 | Whisper large-v3（Plan A 基准） | 92 | 0.59% | 0.036 s | 2 |
| u001 | FunASR paraformer-en | 49 | 9.66% | 3.026 s | 46 |
| u001 | FunASR SenseVoice | 61 | 11.74% | 1.938 s | 35 |
| u061 | Whisper large_snapped（Plan A 基准） | 82 | 3.36% | 0.145 s | 3 |
| u061 | FunASR paraformer-en | 36 | 9.64% | 3.408 s | 34 |
| u061 | FunASR SenseVoice | 55 | 14.16% | 21.245 s | 22 |

- u001 两个 FunASR 数字与 §12.3 完全一致，说明 `run_funasr_lab.py` 与当初手工实验口径相同。
- u061 SenseVoice 的 21.245 s MAE 是词级匹配被大段错配拉偏的结果，听感/断句请以页面试听为准，不要只看 MAE。
- 页面不写回任何字幕，也未调用 Studio 保存；只读取实验目录中的 WAV 与 JSON。

### 13.3 Paraformer 后处理优化（2026-12-03）

- 做法：把 Whisper 基准用的 `post_split`（短应答/低置信度插入语规则）+ `snap_boundaries`
  （5ms RMS 能量谷、±50ms）接到 FunASR paraformer-en 输出上。
- paraformer-en 英文模型**没有原生词级时间戳**（只有整句 `sentence_info`），
  因此按整句词数比例合成近似词时间，再跑 `post_split_lesson.py` / `snap_boundaries.py`。
  合成词时间只用于切句位置，不参与 WER 计算。

| 单元 | 方案 | 句数 | WER | 句首 MAE | 跨句片段 | 说明 |
|---|---|---:|---:|---:|---:|---|
| u061 | paraformer-en 原始 | 36 | 9.64% | 3.408 s | 34 | Plan A |
| u061 | + 二次切句 | 38 | 9.64% | 3.287 s | 35 | 命中 2 处 `i know` 规则 |
| u061 | + 切句 + 边界对齐 | 38 | 9.64% | 3.291 s | 35 | 25 处边界微调 |
| u001 | paraformer-en 原始 | 49 | 9.66% | 3.026 s | 46 | Plan A |
| u001 | + 二次切句 | 49 | 9.66% | 3.026 s | 46 | 规则未命中 |
| u001 | + 切句 + 边界对齐 | 49 | 9.66% | 3.029 s | 46 | 20 处边界微调 |

- 结论：**后处理基本无效**。WER 完全不变，MAE 只有百分秒级波动，跨句数甚至略升。
  根因是 paraformer-en 的文本与 VAD 分段本身与人工字幕差异太大，句界微调救不回来；
  继续在 Paraformer 上堆后处理没有意义，应回到 Whisper large-v3 文本/时间戳。
- 新方案已加入对比页：FunASR Plan C（二次切句）与 Plan D（切句 + 边界对齐，默认打开）。

### 13.4 默认回退与 Studio 句级播放复核（2026-12-03）

- 按用户决定，管理台与 Studio 默认引擎改回 **Whisper large-v3**；FunASR + paraformer-en + 话者分离保留可选。
  Python 侧 `asr.py` / `pipeline.py` 的默认模型也改为 large-v3（需重启进程加载）。
- 用户反馈：u001「As always, you can follow everything just by...」在实验页点句试听正常，
  Studio 点同句只听到「you can follow everything just by...」。复核结果：
  - 实验页 `current` 与 `large_prod` 该句均为 `37.72 → 40.64`；
    Studio 加载的 v29 LRC 该句 `start=37.72`，`finish()` 推出 `end=40.64`（下一句 40.66−0.02），三者一致。
  - 从 Studio 实际播放的 MP3 和实验页 WAV 各截取 37.72s 起的 3 秒，转写结果都是
    `as always / you can follow everything just by`，媒体内容没有错位。
  - Studio `playRow()` 在 5 种前置播放位置（0/100/39/37.71/300s）下点击该句，均先落位到 37.72 再播放；
    未复现吞字。`test_row_seek.js` 与 `lingua-web/tests/seek-play-race.test.js` 全部通过。
  - 学习页 `afterSeek()`→`seekTo()`→`play()` 与 Android `seekSafe()`→`settleSeek()`→`play()` 同样是“等落位再播”。
- 结论：当前代码路径里生成、展示与播放逻辑一致，本机浏览器无法复现用户描述的现象。
  若仍出现，需要用户提供浏览器/系统与可复现录屏，重点看该次 `seeked` 实际落点。

### 13.5 学习页点句「播完即停」修复（2026-12-03）

- 用户反馈 #53/#54（280.14→290.76、290.78→297.74）在学习页听到的内容/范围与实验页不同。
- 复核：学习页 `player.segments[52/53]` 的 start/end 与实验页 `current`、`large_prod` 完全一致；
  播放器 MP3 与实验 WAV 在 280.14s 起 4 秒转写结果相同；点击 #53 落位到 280.14±0.3s。
- **真正差异**：实验页/Studio 点句是“播完该句即停”，学习页 `jumpToSeg()` 只 seek 后连续播放，
  除非用户手动开「句停」(`pauseEach`)。这不是时间戳错误，是停止语义不一致。
- 修复：`lingua-web/js/player.js` 增加一次性 `oneShotEnd`，`tick()` 到点暂停并清空；
  `seekTo()` 新 seek 会清掉旧的一次性停止点，主播放按钮 `toggle()` 也会清掉，连续播放不受影响。
  `lingua-web/js/app.js` 的 `jumpToSeg()` 在 seek 落位后设 `oneShotEnd = segEnd(i)` 再播。
- 新增两则回归测试；`seek-play-race.test.js` 8/8 通过。浏览器实测点 #53 落位 280.42、
  到 290.75 自动暂停并清标记，`pauseEach` 仍为 false。

### 13.6 毫秒级时间戳展示（2026-12-03）

- 用户反馈「页面只展示了秒级别，我不知道实际是多少毫秒」，无法核对句首误差。
- 学习页 `lingua-web/js/app.js`：新增 `fmtMs()`（`MM:SS.mmm`，四舍五入到毫秒），
  句子列表 `.seg-time`、大字幕 `cueCard`、学习面板 `currentTime` 改为毫秒显示；
  播放器主时钟/总时长/课程列表仍用 `fmt()`（`MM:SS`），日常界面不额外变长。
- 对比页 `data/asr_timestamp_lab/build_unified_compare.py`：`fmt()` 改为 `MM:SS.mmm`；
  每行增加 `Δ <n> ms`（|Δ|≤200 ms 标绿），指标卡「句首 MAE / 词首 MAE」改为 `n ms`。
- 实测：学习页 #53 显示 `04:40.140 - 04:50.760`（此前 `04:40 - 04:50`）；
  对比页 u001 基准 `03:55.400 → 04:01.780`、FunASR 行 `Δ +1930 ms`、指标 `36 ms → 3029 ms`；
  u061 指标 `145 ms → 3291 ms`。
- 测试：`lingua-web/tests/app-playback.test.js` 时间断言改为毫秒格式，并给测试假播放器补
  `segEnd()`（与 `player.js` 接口一致；13.5 的 `oneShotEnd` 改动会让该用例报
  `App.player.segEnd is not a function`）。`node --test lingua-web/tests/*.test.js` 245/245 通过。

### 13.7 Android 1.5.5 重新打包与更新投放（2026-12-03）

- 用户反馈「app 没收到更新」。排查：`lingua-android/app/build/outputs/apk/release/`
  的 `app-release.apk` 还是 11-22 构建的 `versionCode 21 / 1.5.4`，而 App 源码在
  11-28（字幕分段、点句跳转、精听等）和 12-02（`PlaybackService`）都有改动，
  Hub `/api/app/version` 返回的也是 21，与手机已装版本相同，所以 App 自更新判定「已是最新」。
- App 字幕行时间改为毫秒：`PlayerScreen.kt` 新增 `fmtMs()`（`MM:SS.mmm`），
  左侧序号列 `38.dp → 52.dp`，避免 9 个字符换行。
- 版本提升：`versionCode 22 / versionName 1.5.5`，执行 `gradlew assembleRelease` 重新生成
  `app-release.apk` 与 `version.json`；`testReleaseUnitTest` 通过。
- 投放验证：`http://langsync.local:31366/api/app/version` 返回
  `versionCode=22, size=13907906, sha256=7aa71c81…`；从 Hub 下载
  `/app/app-release.apk` 后 sha256 与 `version.json` 一致，`aapt dump badging` 显示
  `versionCode='22' versionName='1.5.5'`。手机端打开 App 即会提示更新。
- 后续所有 App 打包统一走仓库根目录的 `pack-app.py`（`python pack-app.py --notes "..."`），
  规则已写入 `CODEBUDDY.md`：自动按当前投放版本递增 `versionCode`、重建 APK、
  重算 sha256/size 与 UTF-8 更新说明、校验 `/api/app/version`。不要再手工提版本或
  手写 `version.json`（旧的「下次记得带 `-PupdateNotes`」提醒已由脚本固化）。

### 13.8 App 点句偶发「带上上一句尾巴」修复（2026-12-03）

- 用户反馈：对比页/学习页同一时间戳点句精准，App 上「时好时坏」——有时精准从目标句开始，
  有时先冒出上一句末尾；离线、缓存好、字幕已更新时同样出现。
- 根因不是时间戳，也不是缓存/网络：`PlaybackService.seekSafe()` 在播放状态下直接
  `player.seekTo()`。Media3 的 seek 要经应用线程 → 播放线程 → 渲染器 flush，
  这段窗口里旧位置已缓冲的音频仍在输出；目标句首通常紧贴上一句结尾（如 04:50.780），
  残响听起来就是「上一句的尾巴」。窗口长度取决于当时是否在播、缓冲与调度，所以时好时坏。
  网页播放器 13.5 已改成 `pause → seeked → play`，先停再 seek，所以没有该现象。
- 修复：`seekSafe()` 在 `playAfterSeek=true` 且当前正在播放（`isPlaying || playWhenReady`）时
  先 `pause()`，再 `seekTo()`；`settleSeek()` 在 seek 落位后 `play()` 恢复。
  新增 `resumeAfterSeek` 状态，由 `resetSeekPending()` 统一清理。
  「逐句停」路径本来就是先 `pause()` 再 seek（`playAfterSeek=false`），行为不变；
  拖动进度条（`seekTo` → `seekSafe(target)`）也不受影响。
- 诊断：logcat / RemoteLog 的 `Player` 日志新增
  `seekSafe target=… playAfter=… wasPlaying=… pos=…` 与
  `seekSettled target=… pos=… playAfter=…`，可直接对比落位是否与目标一致。
- 发版：修复先进入 1.5.6 (23)，随后按新规则用 `python pack-app.py` 重新投放为
  **1.5.7 (24)**；`assembleRelease` + `testReleaseUnitTest` 通过，Hub
  `/api/app/version` 已返回 24，下载 APK 的 sha256 与 `version.json` 一致。

### 13.9 App 播放诊断日志与一键上报（2026-12-03）

- 目标：点句偶发「带上一句尾巴」这类问题时，用户不用 adb，也能把现场证据交回来。
- 三层结构（`RemoteLog.kt`）：
  1. logcat + 内存环形缓冲 3000 行（原有）；
  2. 新增按行落盘 `files/logs/lingua-trace.log`，2 MB 轮转、保留 `.1`，
     进程被杀/重启后仍能取到现场；
  3. 设置 →「局域网 · 更新与日志」→「上传日志」：上传最近 3000 行 + 设备/版本/报告编号，
     `POST /api/app/log`，Hub 原样追加到 `data/logs/app.log`。
- 日志格式：`MM-dd HH:mm:ss.SSS Tag: key=value ...`，关键事件：
  - `playSegment i -> idx`：用户点了第几句；
  - `seekSafe target=… playAfter=… wasPlaying=… pos=… seg=… offset=… route=… state=…`：
    发起定位时的目标、旧位置、播放通道；
  - `isPlaying=false/true pos=… playWhenReady=… route=…`：暂停与恢复的真实时刻；
  - `seekSettled target=… pos=… delta=… cost=…ms playAfter=… route=…`：
    落位位置、与目标的偏差、从发起到落位的耗时；
  - 每秒 `tick pos=… idx=… seg=… playing=…`：播放推进上下文。
- 提交步骤（用户侧）：
  1. 复现问题（点那句，听到尾巴）；
  2. 进「设置 → 局域网 · 更新与日志」点「上传日志」；
  3. 界面显示 `已上传：R20261203-…`，把编号发出来即可。
- 定位方法（开发侧）：
  ```python
  import json
  for line in open('data/logs/app.log', encoding='utf-8'):
      o = json.loads(line)
      if o.get('report') == 'R20261203-...':
          print(o['text'])
  ```
- 判读：
  - 正常顺序是 `seekSafe wasPlaying=true` → `isPlaying=false`（暂停）→ `seekSettled … cost=0~2ms`
    → `isPlaying=true`（恢复）。1.5.7 的旧日志里 `seekSettled` 与 `seekSafe` 同毫秒，
    因为 ExoPlayer 的 `currentPosition` 会先在应用层跳到目标，`delta` 不能当音频落位误差；
  - 关键看 `offset=`（非 0 会让所有句子整体偏移）、`route=`（bt 输出延迟通常 100–200ms）
    以及复现句 `target` 与上一句 `end` 的间距（数据本身是否重叠）；
  - 若 `isPlaying` 的 false→true 顺序完整、`cost` 正常、`offset=0`、`route=speaker` 仍能听到
    尾巴，再怀疑音频文件头/解码器延迟，需要保留该报告继续查。
- 发版：`python pack-app.py --notes "…"` 投放为 **1.5.8 (25)**，Hub 已返回 25，
  APK 内已确认包含 `lingua-trace.log`、`seekSafe/seekSettled`、`report=` 等新日志标记。

### 13.10 1.5.8 首份上报日志分析（2026-12-03 23:51）

> 结论已更正：用户实测「断开蓝牙后现象完全一样」，蓝牙输出缓冲的说法作废，
> 真正原因见 13.11。本节保留时序分析部分（暂停→定位→恢复链路确实正常）。

- 报告 `R20261203-235145-538`，HONOR BVL-AN16 / Android 17 / 1.5.8 (25)，3.5 分钟、
  205 行、18 次点句，`offset=0`，`route=bt`（全程蓝牙）。
- 每次「播放中点句」的时序都一致：`playSegment` → 3–8ms 后 `isPlaying=false`（暂停生效）
  → `seekSafe` → `seekSettled` `cost=0–1ms` → 23–43ms 后 `isPlaying=true`；
  目标值与 LRC 完全一致（#53 `target=290780` 即 `04:50.78`，#54 `297760` 即 `04:57.76`）。
  未发现「先 seek 后暂停」或落位偏差的样本。
- 这段日志只能证明「播放器的位置标签等于目标」，不能证明「解码出来的声音等于目标」：
  `currentPosition` 由容器的时间标签推导，容器标签本身错了，日志依旧 `delta=0`。

### 13.11 真正原因：MP3 Xing 目录精度导致 seek 偏早 0.2–2.3 s（2026-12-04）

- 现象：App 点句从上一句尾巴开始；同一时间戳在对比页（`u001.wav`）完全准确。
- 关键差异是音频容器：App 播 `data/courses/cbe/media/t-audio.601a83b9.mp3`
  （4 990 439 B，ID3 264 B，15 095 帧，Xing+Info，44.1 kHz，394.318 s，VBR 32–256 kbps），
  对比页播 `data/asr_timestamp_lab/u001/u001.wav`（PCM，按块精确定位）。
- Media3 1.4.1 的取位算法（反编译 `media3-extractor-1.4.1.aar` 的
  `androidx/media3/extractor/mp3/XingSeeker` 确认）：
  `scaledTime = timeUs * 100 / durationUs` → 在 100 个 TOC 值之间线性插值 →
  `position = round(tocValue / 256 * dataSize)`；返回的 `SeekPoint.timeUs` 就是**请求时刻**。
  也就是说播放器认为「这个字节就是我要的时间」，不会再做任何纠正。
  `SeekParameters.EXACT` 本就是默认值；`IndexSeeker` 只在 `FLAG_ENABLE_INDEX_SEEKING`
  且目标落在已索引区间（100 ms 内）才生效，首跳用不上。
- 逐帧走表复算本课 76 句（按上面的公式，用真实帧偏移当基准）：
  偏早中位数 **−0.66 s**，最大偏早 **−2.32 s**，最大偏晚 **+0.91 s**，
  61/76 句偏差超过 0.3 s。本课句间只隔 20 ms（#52 结束 290760、#53 开始 290780），
  所以任何偏早都恰好落在上一句末尾——与「从上一句尾巴开始」完全吻合。
- 量级由 TOC 精度决定：100 格 × 8 位，5 MB 文件每格 19 KB ≈ 1.6 s 音频，
  插值再准也只能到 ±0.8 s。实测把 TOC 换成「正确值」后残余仍有 ±0.76 s，
  **改 TOC 无效**；CBR 换算对 VBR 文件同样不成立（`FLAG_ENABLE_CONSTANT_BITRATE_SEEKING_ALWAYS`
  会按首帧 64 kbps 外推，误差更大）。
- 修复：给每首 MP3 生成一份 AAC/M4A 副本（同目录、同 stem、多 `.exact` 后缀）。
  MP4 用样本表定位（`Mp4Extractor.getSeekPoints` 取 `TrackSampleTable` 的
  `timestampsUs/offsets`），实测 76 句落位误差 **0～−22.9 ms**，即最多晚 23 ms 起播，
  不可能再提前把上一句带出来。
- 实现：
  - `backend/hub/seekfix.py`：`ffmpeg -vn -ac 1 -c:a aac -b:a 64k -movflags +faststart`，
    写 `.part` 后原子改名；副本存在即可信（文件名里的 sha 是内容摘要）。
    副本缺失时保持 mp3 并排后台队列转换（单线程、串行、失败只记日志）。
  - 读时替换，不落盘：`store.refresh_series`（决定 rev）、`pack.course_json`（course.json）、
    `api_v1.v1_unit`、`api_legacy.pwa_episode` 统一调 `seekfix.apply`，
    同时改 `url` / `mime=audio/mp4` / `size`。源数据里的 url 永远指向原始 mp3。
  - 单测 `backend/tests/test_seekfix.py`：有副本才换、没副本保持、视频/外链/越界路径不动。
- 实测：394 s 音频转码 1.57 s，产物 3.27 MB（原 mp3 4.99 MB）；
  `/api/v1/course/cbe.json` 的 u001 音轨已变为
  `http://langsync.local:31366/media/t-audio.601a83b9.exact.m4a`，`mime=audio/mp4`。
- 客户端影响：App 的音频缓存键含扩展名（`cachedAudio(..., extension())`），
  换 m4a 后会重新下载；`unit_rev` 把 `t.url` 计入摘要，所以 rev 变化 → App 提示课程有更新。
- 回退：删掉 `*.exact.m4a` 即回到 mp3 行为，不需要改代码。

