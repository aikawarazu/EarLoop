# 学习页全屏工作台与教材生成编排设计（2026-11-22）

> 历史设计快照。文中模型名是当时的实验配置；2026-12-18 起默认 worker 模型已改为
> `deepseek-v4.1-flash`，现行默认见 `lrcstudio/engine/ai.py`，本文数据不重写。

## 背景与目标

参考站点 `https://vel.yueshu365.com/video-example` 是全屏双栏视频精听工作台：左侧窄导航、播放器略宽 / 字幕略窄、字幕独立滚动、底部固定控制条、辅助功能走左侧抽屉。当前 lingua-web 学习页为普通流式页面：播放器在上、字幕与教材面板在下、页面整体滚动、控制条在末尾，视觉局促且笔记要翻到字幕底部。

同时，教材生成目前按 24 句/块串行调用，1194 句的 breaking-bad-se01 需要约 50 次 enrich 调用（带 AI 纠错约 90 次），且 words/phrases/grammar 只有 `seg`（全局句号），无法定位句内词元，因此做不到“悬浮字幕即显示词组/单词/语法讲解”。

本项目分两阶段实施：**先布局，后生成**。

## 已验证的事实

- 参考站字幕列表有独立滚动条，页面本身不滚动；播放键在底部控制条中央且用橙色强调；笔记/生词本/目录在左侧窄栏。
- `data/courses/series-ae07dbfe/u001` 即 breaking-bad-se01：1194 句、字幕约 50 KB、`content/u001.json` 目前为空壳（words/phrases/grammar 全为 0）。
- 现有 content 条目只有 `seg`，全库无 token offset / char span 字段；前端 `lookupWord` 只查 `content.words`，无 hover 事件。
- 火山方舟 Agent Plan（`https://ark.cn-beijing.volces.com/api/plan/v3`，`deepseek-v4.1-flash-economy`）连通正常。48 句小样本实验：24 句/块=2 次调用约 110 秒；48 句/块=1 次调用约 76 秒；产出数量与质量相当（ economy：12 词 / 7~15 短语 / 4~5 语法；flash 约 12 词 / 13 短语 / 6 语法但耗时约 184 秒）。
- 仓库当前没有 git 提交历史，因此本设计文档只写入工作区，不做提交。

## 非目标

- 不改 Android 客户端与旧的 `英语学习App项目-交接包`。
- 不做工具调用式（function calling）的完全自主 agent。
- 不改 LRC/SRT 解析规则和字幕文本本身。

## 架构与组件

### 1. 学习页全屏工作台（阶段一）

DOM 形态：

```
#view-study.study-shell            height:100dvh; overflow:hidden; display:flex
├─ .study-rail                     flex:0 0 60px；重点词/词组/语法/笔记/生词本/目录
└─ .study-workspace                flex:1; min-width:0; display:flex; flex-direction:column
   ├─ .study-topbar                flex:0 0 40px；标题 + 字幕轨/媒体轨 + 收藏/字号
   ├─ .study-split                 flex:1; min-height:0; grid 1.12fr / .88fr; gap 8px
   │  ├─ .col-player               #stage（video/audio 封面）+ .cue-card（当前句双语高亮）
   │  └─ .col-transcript           flex column; min-height:0; overflow:hidden
   │     ├─ .transcript-tabs       sticky top；双语/原文/译文
   │     └─ #seg-list              flex:1; min-height:0; overflow-y:auto; overscroll-behavior:contain
   └─ .player-controls             flex:0 0 60px；进度条 + 三组按钮
```

关键行为：

- 学习视图激活时页面级滚动禁用；页面高度用 `100dvh` 适配移动端浏览器。
- 字幕列表独立滚动，当前句进入可视区时平滑滚动；鼠标滚轮在字幕区不会带动整页。
- 每条字幕：`#序号`、时间区间、双语文本、内联高亮、右下角悬浮工具（收藏/朗读/复制/单句循环），默认低透明度，hover 变清晰。
- 底部控制条：左侧字幕模式/句停/循环/倍速/A-B；中央上一句/播放/下一句，播放键橙色实心；右侧跟读/听写/挖空/笔记/画中画。练习模式按钮从右栏顶部移到控制条。
- 笔记、重点词、词组、语法、生词本、目录由左侧栏打开同一个抽屉，抽屉覆盖在工作区之上，不占用字幕宽度；抽屉内可直接查看/编辑当前句笔记。

### 2. 数据与悬浮讲解

数据扩展（全部可选，向后兼容）：

```json
{
  "word": "protective layer", "seg": 6,
  "start": 31, "end": 47,
  "tokenStart": 6, "tokenEnd": 8,
  "kind": "phrase", "ref": "phrases:3"
}
```

- `start/end` 为该句 `en` 文本的字符偏移 `[start,end)`；`tokenStart/tokenEnd` 为句内词元索引 `[start,end)`。
- 生成阶段由程序按原文做归一化、词边界匹配后写入；不让模型输出偏移，避免幻觉。匹配失败时保留条目但不写 span，前端退回现有启发式匹配。
- 前端加载教材后按 `seg` 建索引；字幕词元渲染时携带 `data-seg/data-wi`，并合并同短语/语法的词元为同一 `data-ref`。
- `pointerenter` 词元时查索引，弹层显示：单词（音标 + 释义 + 例句）、短语（用法）、语法（标题 + 结构 + 说明 + 例句）。弹层定位跟随鼠标并做视口边界收敛；`pointerleave`/Esc 关闭。点击仍走既有“加入生词/挖空揭示”逻辑。
- 旧教材（无 span）使用现有 `modes.js` 的词形匹配做高亮，hover 只能给出词级结果，不报错。

### 3. 教材生成编排（阶段二）

流水线：

1. **规划**：取前约 100 句和课程元信息，调用 economy 模型一次，输出体裁（旁白/对话/讲座）、推荐分块密度、统一术语表（≤30 条）。纯规则兜底，模型失败不影响后续。
2. **并行生成**：`ThreadPoolExecutor(max_workers=genConcurrency，默认 2、上限 4)`。每块 48 句/6000 字符，提示词带术语表；沿用现有确定性校验（seg 合法、原文命中、选项合法）和连续失败熔断。worker 用 economy。
3. **汇总复核**：全局去重、span 对齐、补缺；调用 flash 一次整合摘要、lead.goals/tips，检查术语一致性与明显缺漏；仍失败时用现有“前 3 句中译拼接”兜底。
4. **落盘**：沿用 `store.save_content()`；若请求 `zh` 或做过纠错，仍写回字幕新版本。

配置与运维：

- `ai_config.json` 增加 `genConcurrency`（2）、`genChunkSentences`（48）、`genChunkChars`（6000）、`orchestrator`（true）。
- 关闭 `orchestrator` 时回到现有串行路径，便于 A/B 对照和故障回滚。
- 保留现有 job 队列、取消事件、进度回调；进度分阶段上报（规划 5% / 生成 85% / 复核 10%）。
- 单请求超时沿用 `timeout`（180 秒，可配到 900）；每个 worker 独立重试 1 次；连续失败 3 次熔断。

## 错误处理

- 规划模型失败：用默认术语表和 48 句分块继续。
- 单个分块失败：记 warning 并跳过；连续 3 块失败中止整课，不写回内容。
- span 匹配失败：条目保留但不可精确 hover，前端使用旧匹配逻辑。
- 前端 hover 查不到条目：显示轻量“本课未收录该讲解”提示，不抛异常。
- 抽屉打开时字幕继续播放并可滚动；抽屉不拦截播放器控制。

## 测试与验收

- 布局：1440×900 与 390×844 两种视口检查——页面无整页滚动条、字幕独立滚动、控制条固定、抽屉不挤压字幕。
- 交互：鼠标悬浮字幕词/短语/语法出现正确弹层；点击仍可加入生词；切换双语/原文/译文不影响高亮。
- 数据：用 `cbe/content/u001.json`（已有 words/phrases/grammar）验证旧教材兼容；构造带 span 的样本验证精确匹配。
- 生成：对 breaking-bad-se01 前 48 句跑 dry-run，对比 24/48 分块数量与耗时；全课跑一次（apply=true）后检查 `counts`、warnings、抽查 5 句的 span 是否在原文中真实命中。
- 回归：`python -m py_compile`、前端 JS `node --check`、后端 `/api/v1/ai/config` 与 `/api/v1/ai/models` 接口自检。

## 实施顺序

1. 学习页全屏布局与滚动隔离（HTML/CSS，保留现有 JS 接口）。
2. 控制条重排与左侧抽屉（含笔记当前句编辑）。
3. 字幕内词/短语/语法渲染与 hover 弹层（先用现有 `modes.js` 启发式高亮）。
4. 生成编排：配置、规划、并行 worker、复核、span 写入。
5. 用 breaking-bad-se01 跑全课生成并验收，再打开精确 hover。
