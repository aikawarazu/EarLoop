# 学习页底栏与词条浮层调整设计

- 日期：2026-11-27
- 状态：设计已确认，待写实施计划
- 涉及项目：`lingua-web`（前端）、`lrc-studio`（后端注解生成）

## 背景

用户在 `.but` 这类普通词上悬停时，弹出的是语法卡（例如 `sound + 形容词 / sound like + 名词`），而不是词条解释。原因是语法点的 span 由“例句整句匹配”得出，把 `but` 也纳入了可讲解 token；前端 hover 又优先读取注解，没有先查词表。

用户还希望学习页底部播放栏改为源站样式：圆形小图标 + 下方说明、中央大号橙色播放键；没有实现的功能不要放上来。

## 目标 / 非目标

### 目标

1. 底栏按源站视觉重排，按钮只保留已有实现的功能。
2. hover 单词时先查词表，命中则显示词条；未命中才回退到语法注解；都没有则不弹卡。
3. 后端语法 span 排除功能词，避免新生成 content 再出现同类问题。
4. 保留现有按钮事件绑定、快捷键和状态语义，不需要迁移数据 schema。

### 非目标

- 不新增播放功能（全屏、翻译、纯音频、静音、下载、背景等本次不做）。
- 不改变 `content.json` 的 schema 与 Hub API。
- 不在设计阶段直接重写已有 `content` 数据；是否重刷留到实施阶段确认。

## 设计 A：底部播放栏

### 文件

- `lingua-web/index.html`（学习页 footer，约 135-172 行）
- `lingua-web/css/study.css`（学习页底栏样式，约 394-476 行）
- `lingua-web/css/theme-warm.css`（主播放键与 chip 样式，约 68-85、332-368 行）

### 按钮集合

按代码中已确认存在的实现，底栏只保留：

- 左组：字幕模式（`btn-submode`）、句停（`btn-pause-each`）、循环（`btn-loop`）、倍速（`btn-rate`）。
- 中组：上句（`btn-prev`）、播放（`btn-play`）、下句（`btn-next`）。
- 右组：屏词（`btn-vocab-toggle`，参照源站的「词」按钮）、字号减小/放大（`btn-font-dec` / `btn-font-inc`），以及「更多」抽屉。查词仍是点/悬停句中单词的既有行为，不额外占一个按钮。

以下功能已存在但源站底栏没有直接位置，收进「更多」抽屉：模式按钮组（`mode-btns`：双/原/译/空/盲/跟）、收藏本句、播单、挖空、听写、跟读、笔记、画中画。三列布局保持 `minmax(0,1fr) auto minmax(0,1fr)`，播放键居中。

明确不放：全屏、翻译、音频、静音、下载、背景、AB（当前 `ab-tools` 为隐藏状态）。

### 视觉与绑定

- `.chip` / `.pbtn` 统一为圆形小图标，`data-cap` 生成下方说明文字。
- `.ctrl-center .pbtn.main` 使用橙色大圆按钮。
- 窄屏/矮屏保留横向滚动或收缩尺寸，避免说明文字换行挤压图标。
- 所有现有 `id`、`data-act`、`data-tab`、`data-drawer` 不变，`bind()` 中的事件映射不动；「更多」抽屉只改变这些按钮的 DOM 位置，不改变其属性。
- `app.css:101` 目前用 `display:none !important` 在学习页隐藏 `btn-vocab-toggle`、`btn-font-dec/inc`、`btn-loop-count` 等。实施时需在 `study.css` 中以同等或更高优先级覆盖，让「屏词」「字号」按钮真正显示；其余仍隐藏的按钮不因此恢复。

## 设计 B：词条优先与后端 span 修正

### 前端：hover 查询顺序

文件：`lingua-web/js/app.js`、`lingua-web/js/modes.js`。

当前 hover 路径：`pointerover` → `LModes.explainAt(si, wi, text)` → `annotationHtml(...)` → `LStudyUI.popoverAt(...)`。注解索引在 `modes.js:423-478` 构建，语法条目优先占用了 `but` 的 token。

调整为：

1. `pointerover` 取到句子索引 `si`、词序 `wi` 和词文本后，先调用词表查询：按当前句的 `seg` 命中 `content.words`，并用规范化词形（小写、去首尾标点）匹配 `word`。
2. 命中：渲染词条卡并结束，不读取该 token 的注解。
3. 未命中：调用既有 `LModes.explainAt()` 回退到语法/短语注解。
4. 都没有：不弹卡。

复用 `lookupWord()`（`app.js:1176-1200`）已有的词形匹配逻辑，避免两套规范化规则。

### 后端：语法 span 排除功能词

文件：`lrc-studio/lrcstudio/engine/span.py::attach_spans()`（约 40-62 行），候选来源顺序为 `examples → structure → title`，`locate_span()` 在句内找到连续词序列后写入 token 区间。

调整：

- 对语法条目的候选文本做 token 切分后，过滤停用词（如 `but`、`the`、`a`、`an`、`of`、`in`、`to`、`and` 等）。
- 只在剩余内容词上做 span 匹配；若过滤后没有可匹配内容词，则该语法条目不挂 span，不生成 hover 注解。
- 词条、短语的 span 逻辑不变。

增加一个可显式调用的重新挂载命令/脚本，用于对已有 `content` 文件按新规则重算 span。该命令只改 `words/phrases/grammar` 的 `tokenStart/tokenEnd/seg` 等 span 字段，不改讲解正文。实施阶段先验证命令输出，再确认是否对现有数据执行。

## 数据流与错误处理

- 底栏：仅 DOM/CSS 改版，音频状态、播放控制、模式状态仍由现有 JS 管理；「更多」抽屉只是容器变化。
- hover：输入是 `seg`、`wi`、词文本；输出是词条卡、注解卡或无卡。查询失败不应抛错中断后续 hover。
- 后端重刷：只写 span 字段，保留讲解文本；执行前 dry-run 输出将变更的条目数。

## 测试计划

1. 前端手动验证：hover `but` 显示词条（若词表有该词）或语法回退（若词表无该词）；hover 重点词显示词条；无对应内容时不弹卡。
2. 底栏浏览器核对：按钮顺序、图标+说明、中央播放键；逐个验证保留按钮功能；验证「更多」抽屉内按钮可用；验证「屏词」按钮可显示并能切换屏内词汇栏。
3. 后端单测：`lrc-studio/tests/test_span.py` 增加“语法例句含功能词时，功能词不被挂进语法 span”的用例；现有 span/enrich 测试保持通过。

## 风险与处理

- 风险：收进「更多」后部分按钮可见性降低。处理：抽屉入口常驻，按钮属性不变，快捷键仍可用。
- 风险：后端过滤停用词后，某些语法点失去 span。处理：这是预期行为；讲解正文仍保留，用户仍可在语法卡片中查看。
- 风险：重刷已有 content 影响面较大。处理：实施时默认不执行，先 dry-run 并经用户确认后再跑。
