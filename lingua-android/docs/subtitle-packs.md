# 字幕包与智能分段规范（v2）

面向三类实现者：

- **课程包制作工具**（LRC Studio / `tools/build_pack.py` 等）：按本文输出数据；
- **资源站 / 服务端**（Lingua Hub `backend/run.py`、自建静态服务）：按本文提供清单与文件；
- **App 开发者**：按本文解析、缓存、同步。

数据结构本身写在 `docs/course-package.md` 第 4.2 / 4.3 节，JSON Schema 在 `docs/course-package.schema.json`。本文只规定「怎么产出、怎么同步、怎么校验」。

## 1. 三个硬约束

1. **一句字幕包只对应一个音频**：`audio[]` 的每个条目可以挂 `subtitles[]`，不允许跨音频复用同一个包（分段与时间轴都不同）。
2. **包的 `id` 在同一音频内唯一且稳定**：`id` 变了，客户端的缓存和用户选择都会丢。
3. **分段用句子序号，不用毫秒**：`paragraphs[].start/end` 指向该字幕包里的句子下标（0 基、半开区间）。时间轴可以重做，段不会错。

## 2. 制作工具需要改什么

### 2.1 输出结构

每个 `audio` 条目保留原有 `lrc`（给老版本 App），同时输出 `subtitles[]`：

```json
{
  "variant": "new",
  "label": "新版英音",
  "url": "media/001.mp3",
  "lrc": "subtitles/001.en-zh.lrc",
  "subtitles": [
    {
      "id": "en-zh",
      "label": "英中对照",
      "lang": "en",
      "translation": "zh",
      "file": "subtitles/001.en-zh.lrc",
      "version": 1,
      "segmentation": {
        "mode": "explicit",
        "paragraphs": [{ "start": 0, "end": 4 }, { "start": 4, "end": 9 }]
      }
    }
  ]
}
```

要求：

- `schemaVersion` 写 `2`（App 兼容 1，但写 2 表示确实有扩展内容）；
- `file` 的命名建议 `<unitId>.<packId>.lrc`，例如 `001.en-zh.lrc`；扩展名必须是 `.lrc`；
- 同一音频有多个包时，`lrc` 指向默认包（一般是列表第一个），保证老客户端可用；
- `version` 每次内容变化都要 +1；如果有内容哈希，填 `sha256`（小写十六进制）；
- `label` 用用户能看懂的名字（「英中对照」「纯英文」「慢速版」），不要只写 id。

### 2.2 分段怎么产出

优先级从高到低：

1. **显式段（推荐）**：源字幕（SRT/VTT）本身按段组织时，直接把每段的起始/结束句转成 `paragraphs`。人工校准时也输出显式段。
2. **自动参数**：没有段信息时，输出 `"mode": "auto"` 并给参数（`maxSentences` / `maxDurationMs` / `breakOnPauseMs` / `breakOnSentenceEnd`），让客户端算。
3. **不输出**：App 会按默认参数自动分段，但不同设备结果一致（纯本地计算），可以接受。

显式段的校验：

- `start < end`，且 `end <= 该包句子总数`；
- 段按 `start` 升序、不重叠；
- 允许留空档（App 会把没覆盖的句子单独成段），但不建议。

### 2.3 增删改的工作流

| 操作 | 工具侧 | 客户端侧 |
|---|---|---|
| 新增字幕包 | 加一个 `subtitles[]` 条目和对应 LRC | 「更新字幕」后出现新包，可切换 |
| 修改时间轴/文本 | 覆盖 LRC，`version` +1（或改 `sha256`） | 重新下载并替换缓存 |
| 删除字幕包 | 从 `subtitles[]` 移除条目，删掉 LRC | 同步后该包消失；用户选择回退到第一个包 |
| 只改分段 | 只改 `segmentation`，LRC 不动 | 不影响音频缓存，重读分段即可 |

**不允许**复用旧 `id` 指向完全不同的内容（例如把 `en-zh` 从英中改成纯英文）。要换内容就新增 id。

### 2.4 打包

- zip 内保持 `course.json` + `subtitles/` + `media/` 的相对结构；
- zip 路径分隔符必须是 `/`（Windows `Compress-Archive` 会写 `\`，App 已兼容，但工具应主动用 `/`）；
- 资源站上的目录形式课程包与 zip 形式保持同一份 `course.json`，避免两边字幕包列表不一致。

## 3. 同步协议

### 3.1 客户端判定「有没有更新」

按以下顺序，任意一个不同就重新下载：

1. `subtitles[].id` 集合变化（新增/删除）；
2. `version` 变化；
3. `sha256` 变化；
4. 都没有时，按 HTTP 缓存头（`Last-Modified` / `ETag`）判断；服务端不提供则视为不更新。

### 3.2 两种同步方式（对应 App「更新字幕」）

**A. 外链字幕（`file` 是 http/https）**

- 重新拉取每个包的 `file`，覆盖本地缓存；
- 可先 `GET /api/subtitles?path=<课程包>` 核对包列表与 `version`，再决定拉哪些文件。

**B. 本地包（`file` 是相对路径）**

- 选一个新的课程包 zip，App 只把 `subtitles[]` 里的文件复制到已安装目录，不动 `course.json`、`media/`、学习进度；
- 复制后删除对应字幕缓存，播放时重新解析；
- 如果新包改了 `subtitles[].file` 的路径，旧 `course.json` 仍然指向旧路径 —— 这种情况需要整包重新导入（工具侧应尽量保持路径稳定）。

### 3.3 服务端要求

静态服务（Nginx / `python -m http.server` / Lingua Hub）满足以下即可：

- `course.json` 与 `subtitles/*.lrc` 可直接 GET；
- LRC 的 `Content-Type` 为 `text/plain; charset=utf-8`；
- `course.json` 不要长缓存（`Cache-Control: no-store` 或短 `max-age`），否则同步拿不到新列表。

Lingua Hub 额外提供：

| 接口 | 说明 |
|---|---|
| `GET /index.json` | 课程清单，课程条目带 `subtitleUnits`（有字幕的课数）与 `subtitlePacks`（字幕包总数） |
| `GET /api/subtitles?path=<zip\|json\|目录>` | 返回 `{courseId, title, units:[{unitId, variant, packs:[{id,label,lang,translation,file,version,sha256}]}]}` |

`/api/subtitles` 只读，不提供写入；增删改仍由制作工具重新导出课程包完成，避免资源站出现半更新的状态。

## 4. App 侧行为（已实现）

- **解析**：`CourseParser` 优先读 `subtitles[]`，为空时回退 `lrc`（id=`default`）；
- **选择**：设置里的 `subtitleId` 全局记住；当前课没有该 id 时回退第一个包；
- **缓存**：键为 `课程 + 单元 + variant[#packId]`；默认包沿用旧的 `variant` 键，升级不重下；
- **段落**：`Paragraphing` 解析 `explicit` / `auto`；段落循环 `loop=paragraph`，每段重复遍数复用 `sentenceRepeat`；
- **更新**：资源库课程行「更新字幕」支持「从原链接重新下载」与「选择课程包 zip」；
- **热重载**：正在播放时更新字幕，会按当前播放位置重读时间轴与分段，不打断音频。

## 5. 验收清单

制作工具每次导出后跑一遍：

- [ ] `docs/course-package.schema.json` 校验通过；
- [ ] `audio[].subtitles[]` 里每个 `file` 都真实存在，扩展名 `.lrc`；
- [ ] 同一音频内 `id` 不重复；
- [ ] 每个包的句子按时间升序、时间戳格式统一（`mm:ss.xx` 或 `mm:ss.xxx`，不要混用）；
- [ ] `paragraphs` 覆盖所有句子、无重叠、`end <= 句子数`；
- [ ] `version` 有变化时 `file` 内容确实变化（避免客户端无谓重下）；
- [ ] 老字段 `lrc` 仍在且有内容（老版本 App 兜底）；
- [ ] zip 内路径全部使用 `/`；
- [ ] `GET /api/subtitles?path=...` 返回的包数量与 `course.json` 一致。

最小自检脚本（资源站启动后）：

```bash
curl -s "http://127.0.0.1:31366/api/subtitles?path=courses/my-course.json" | python -m json.tool
curl -s "http://127.0.0.1:31366/index.json" | python -m json.tool
```
