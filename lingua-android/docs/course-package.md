# 课程包规范（Lingua 实际支持的字段）

Lingua 不定义新格式，直接采用 [langstu 课程包规范 v1](https://raw.githubusercontent.com/aikawarazu/langstu/main/docs/course-package-spec.md) 的一个**兼容子集**：能读 langstu 的 `data/courses/*.json`，也能读任何按本文写出来的包。

- 格式：UTF-8 JSON（允许 BOM），文件通常叫 `course.json`
- 机器可校验：`docs/course-package.schema.json`（JSON Schema draft-07）
- 解析实现：`app/src/main/java/com/lingua/app/data/Course.kt` → `CourseParser.parse()`

## 1. 最小可用包

```json
{
  "schemaVersion": 1,
  "id": "my-course",
  "title": "我的课程",
  "units": [
    {
      "id": "u001",
      "index": 1,
      "title": "第一课",
      "audio": [
        { "variant": "main", "label": "原声", "url": "https://example.com/audio/001.mp3" }
      ]
    }
  ]
}
```

三条硬性要求：

1. `id` 非空；`nce1` 是历史内置课程的 id（内置教材已移除，不再随包提供）；
2. `units` 非空数组；
3. 每个 unit 的 `audio` 非空，且至少有 `url`。

其余字段缺了不影响导入，只是界面上少显示一点信息。

## 2. 字段表

### 顶层

| 字段 | 必填 | 类型 | 说明 |
|---|---|---|---|
| `schemaVersion` | 否 | int | 缺省按 1；`2` 表示用了「多字幕包 / 智能分段」扩展，字段仍全部可选 |
| `id` | **是** | string | 课程唯一标识，也是本地存储目录名。`[a-z0-9._-]`，不要用中文和斜杠 |
| `title` | 建议 | string | 列表与播放页显示的名字 |
| `subtitle` | 否 | string | 副标题 |
| `level` | 否 | string | 例如 `A1`、`B2` |
| `source.license` | 否 | string | 版权说明，「我的 → 关于内容」里显示 |
| `source.licenseId` | 随包必填 | string | 随 APK 打包时必须声明，且只能取白名单值，见 `app/asset-license-whitelist.json` |
| `source.authorization` | `AUTHORIZED` 时必填 | string | 授权方、范围与凭证编号 |
| `source.audio` | 否 | string | 音频来源说明 |
| `groups` | 否 | array | 分册/单元分组，仅用于展示：`{"id":"p1","title":"Unit 1-24","range":[1,24]}` |
| `units` | **是** | array | 课时列表，见下 |

`specVersion`、`version`、`kind`、`tags`、`lang`、`media`、`counts`、`lessonVideoMap` 等 langstu 字段可以原样保留，Lingua 会忽略，不会改写你的文件。

> 只有**随 APK 打包**的课程包（`app/src/main/assets` 下含 `units` 的 JSON）受许可证白名单约束：
> 必须声明 `source.licenseId`，只允许公共领域或已授权内容。用户自行导入的课程包不受限制。
> 校验命令：`python scripts/check_asset_licenses.py`，`pack-app.py` 发版时会自动执行。

### units[]

| 字段 | 必填 | 类型 | 说明 |
|---|---|---|---|
| `id` | **是** | string | 包内唯一，如 `u001`。**换了 id 旧的学习记录就对不上** |
| `index` | 否 | int | 排序与「上一课/下一课」用；缺省按数组顺序 |
| `title` | 建议 | string | 课名 |
| `lessonLabel` | 否 | string | 例如 `Lesson 1 & 2`，列表第二行显示 |
| `audio` | **是** | array | 至少一条 |
| `contentRef` | 否 | string | 指向课文 JSON，Lingua 只记录不读取 |

### units[].audio[]

| 字段 | 必填 | 类型 | 说明 |
|---|---|---|---|
| `url` | **是** | string | 音频地址，绝对 URL 或包内相对路径 |
| `lrc` | 否 | string | v1 字幕地址；为空表示这门课只能整课播放。v2 里等价于 `subtitles[0]` |
| `subtitles` | 否 | array | v2：一个音频可挂多个字幕包，见 4.2 |
| `variant` | 否 | string | 音轨标识，如 `new` / `1985`。同名 variant 才会被「设置 → 音轨」选中，缺省取第一条 |
| `label` | 否 | string | 音轨显示名，如「新版英音」 |

一个 unit 放多条 `audio` 就是多音轨，播放时按设置里的 variant 挑，挑不到就回退第一条。

## 3. 媒体放哪里（三种都支持）

**A. 绝对外链**——`url` / `lrc` 写完整 `https://…`。早期内置的新概念第一册（已移除）就是这种：包只有元数据，播放时按需拉取。

**B. 包内相对路径**——`url` 写 `media/001.mp3`，`lrc` 写 `subtitles/001.lrc`，和 `course.json` 一起打进 zip：

```
my-course.zip
├── course.json
├── media/001.mp3
└── subtitles/001.lrc
```

导入时整包解压到应用私有目录，相对路径按包目录解析成 `file://`，导入完就是完全离线。

**C. 同目录静态服务**——`course.json` 和 `media/` 放在一个可访问的目录下，用「从链接导入」或局域网导入。App 会记住 `course.json` 所在的 URL 目录作为前缀，把 `media/001.mp3` 拼成 `http://host:port/xxx/media/001.mp3`。Lingua Hub（`backend/run.py`）支持 Range，音频可以边下边播。

> zip 与 C 两种都是「相对路径」，不用改写 JSON。A 才是「绝对外链」。

## 4. 字幕

### 4.1 LRC 格式

```
[00:00.00]Excuse me. | 对不起
[00:02.40]Yes? | 什么事？
[00:04.10]Is this your handbag? | 这是您的手提包吗？
```

- 时间标签 `[mm:ss]`、`[mm:ss.x]`、`[mm:ss.xx]`、`[mm:ss.xxx]` 都认；
- `|` 左边英文、右边中文；只写英文也可以（中文留空）；
- 一句的结束时间取下一句的开始时间，最后一句用音频时长兜底；
- 没有时间标签的行会被忽略，所以可以在文件头放 `[ti:]`、`[ar:]` 这类元信息。

### 4.2 多字幕包（v2）

同一个音频可以挂多个字幕包（不同语言、不同分段方案、修订版），一节课的 `audio[]` 里这样写：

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
      "version": 3,
      "sha256": "9f1c…",
      "segmentation": { "mode": "explicit", "paragraphs": [{ "start": 0, "end": 4 }, { "start": 4, "end": 9 }] }
    },
    {
      "id": "en",
      "label": "纯英文",
      "lang": "en",
      "file": "subtitles/001.en.lrc",
      "version": 1
    }
  ]
}
```

规则：

| 字段 | 必填 | 说明 |
|---|---|---|
| `id` | 建议 | 同一音频内唯一、稳定。缓存和「增删改」都按它比对；缺省 `pack1`、`pack2`… |
| `label` | 否 | 播放页「更多 → 字幕包」里的显示名，缺省用 id |
| `lang` / `translation` | 否 | 主语言 / 译文语言，只用于展示与筛选 |
| `file` | **是** | LRC 地址，绝对 URL 或相对 `course.json` 的路径 |
| `version` | 否 | 内容版本号。变化即视为新内容，客户端重新下载 |
| `sha256` | 否 | 文件哈希，用于同步校验；与 `version` 二选一即可 |
| `segmentation` | 否 | 智能分段配置，见 4.3；缺省按 auto |

兼容与优先级：

1. 有 `subtitles[]` 时**只认**列表里的包；`lrc` 可以保留给老客户端，但不参与播放。
2. 没有 `subtitles[]` 时，`lrc` 自动折成一个 `id="default"` 的包。
3. 两个都为空 → 整课播放，播放页不显示逐句字幕。
4. 客户端按 `id` 记住用户选的字幕包；课程包里被删掉的 id 会自动回退到第一个包。

### 4.3 智能分段（v2）

「逐段循环」以语义段为单位，不再一句一循环。段信息挂在字幕包上，因为同一音频的不同字幕版本分段可能不同。

两种模式：

**explicit（推荐）**——由制作工具按 SRT/VTT 的段结构或人工标注生成，最准：

```json
"segmentation": {
  "mode": "explicit",
  "paragraphs": [
    { "id": "p1", "start": 0, "end": 4 },
    { "id": "p2", "start": 4, "end": 9 }
  ]
}
```

- `start` / `end` 是**句子序号**（0 基、半开区间），不是毫秒。这样重新对时间轴后段不会错位。
- 可以简写成 `"breaks": [4, 9]`（每段结束的句索引，不含）。
- 没被任何段覆盖的句子会被单独成段，不会丢句。

**auto**——数据包里不给段，只给参数，客户端按句数 / 时长 / 停顿 / 句末标点聚合：

```json
"segmentation": {
  "mode": "auto",
  "maxSentences": 4,
  "maxDurationMs": 20000,
  "breakOnPauseMs": 900,
  "breakOnSentenceEnd": true
}
```

| 参数 | 默认 | 含义 |
|---|---|---|
| `maxSentences` | 4 | 一段最多几句 |
| `maxDurationMs` | 20000 | 一段最长时长（毫秒） |
| `breakOnPauseMs` | 900 | 相邻两句间隔超过该值就断段；0 = 不看停顿 |
| `breakOnSentenceEnd` | true | 段里已有 2 句以上时，句末标点 `.?!。？！…` 可作为断点 |

没有 `segmentation` 字段时，按上面的默认值自动分段。

## 5. 打包与导入

| 方式 | 说明 |
|---|---|
| 本地文件 | 「资源库 → 选择本地文件」可多选，`.json` 和 `.zip` 都行；**一个 zip 里可以有多门课**，会全部导入 |
| 链接 | 填 `course.json` 的直链；相对路径按该链接所在目录解析 |
| 局域网 | 电脑跑 `python backend/run.py --root <课程目录>`，手机填 IP+端口，勾选后一键导入并缓存 |

导入时的校验（不满足会被跳过并给出原因）：

- JSON 解析失败 / 没有 `units` / `units` 为空 → 拒绝；
- `id` 为空 → 用文件名兜底；
- `id` 与内置课程相同 → 拒绝（提示「已内置」）；
- 同 `id` 再次导入 → 覆盖旧包（媒体目录一起覆盖，学习记录保留）。

zip 里找包的方式：遍历所有 `.json`，跳过 `index.json`、`manifest.json` 和隐藏文件，`course.json` 优先，同一 id 只取第一个。

## 6. 与 langstu 规范的关系

| | langstu v1 | Lingua |
|---|---|---|
| 读 | 全部字段 | 只读上表列出的字段 |
| 写 | — | 从不改写用户文件；只在解压目录旁写一个 `.lingua-source.json` 记录来源 URL 前缀 |
| 校验 | 完整 schema | 只校验 id / units / audio.url |
| 扩展 | — | v2 增加 `audio[].subtitles` 与 `segmentation`（均可选）；v1 包行为完全不变 |

所以：**按 langstu 规范做的包，Lingua 一定能读**；反过来，只有本文第 1 节那三样必填项的包，Lingua 也能读，langstu 未必。

## 7. 自建资源站（可选）

只想给一台电脑/一个静态服务器放一堆包，让手机点几下就导入，就再放一个清单文件：

```json
{
  "schemaVersion": 1,
  "kind": "lingua-lan-index",
  "name": "我的资源站",
  "courses": [
    {
      "id": "nce2",
      "title": "新概念英语 第二册",
      "units": 96,
      "subtitleUnits": 96,
      "subtitlePacks": 192,
      "size": 72216,
      "kind": "json",
      "path": "courses/nce2.json"
    },
    {
      "id": "cbe",
      "title": "Coffee Break English",
      "units": 50,
      "subtitleUnits": 0,
      "size": 11852538,
      "kind": "zip",
      "path": "packages/cbe.zip"
    }
  ]
}
```

- `path` 相对清单所在目录，App 会自己拼出绝对地址；
- `kind: "zip"` → 整包下载到手机再解压（完全离线）；
- `kind: "json"` → 只拉这一个 json，媒体按相对路径拼到该 json 所在目录（适合媒体已经在服务器上）；
- 清单文件名用 `index.json` 或 `lingua.json`，手机端填 `IP:端口` 后点「连接」即可。

也兼容 langstu 的 `source-site` 清单（`albums[].url` + `unitCount` + `bytes.pkg`），所以把 langstu 的 `data/courses/` 目录整个挂给 `backend/run.py --root` 也能被识别。

Lingua Hub 会自动扫描 `--root` 目录里所有 `.zip` / `.json` 生成上面这份清单，并带 `Range` 支持，不需要手写。

多字幕包相关：

- 清单里的 `subtitlePacks` 是这门课所有音频的字幕包总数（v1 的 `lrc` 也算 1 个），Hub 自动统计；
- `GET /api/subtitles?path=<课程包.zip|json|目录>` 返回逐 unit / variant 的字幕包清单（id、label、file、version、sha256），供同步工具与制作工具自检，见 `docs/subtitle-packs.md`。

## 8. 常见错误

| 现象 | 原因 |
|---|---|
| 导入后列表是空的 | `units` 为空，或每节课都没写 `audio` |
| 能看到列表，点播放立刻失败 | `url` 指向的地址 404 / 需要鉴权 / 不是音频 |
| 「未提供逐句字幕，仅整课播放」 | `lrc` 为空，或 LRC 里一行时间标签都没有 |
| 播放页字幕错位 | LRC 时间戳不是从 0 开始递增，或混用了两种小数位 |
| 导入报「已内置」 | `id` 写成了 `nce1`，换一个 id |
| 局域网导入后音频 404 | `--root` 指错了目录，或媒体不在 `course.json` 的同级/子级 |
