# LRC Studio

本地时间轴制作台。一个独立窗口程序，只在本机读写，不上传任何文件。

## 启动

双击 `startup.bat`。需要 Windows 上装有 WebView2 运行时（Win10/11 一般自带）
和 Python 3.10+；ffmpeg 需在 PATH 中。

装依赖：

```
python -m pip install -r requirements.txt
```

调试用 `debug.bat`（带控制台，窗口里右键可开开发者工具）。

## 无头 HTTP 模式

给资源中心 / 局域网用，同一套能力不开第二个实现：

```
python server.py --host 0.0.0.0 --port 8790
```

浏览器打开 `http://<本机IP>:8790/`。默认只允许访问本次上传的文件；
本机调试可加 `--allow-any` 放开任意路径。

- `POST /api/<method>`：`env/load/read_subtitle/align/ai_parse/enrich/check/export_pack/...`
- `GET /media?p=`：Range 流
- `GET /events`：SSE 进度
- `POST /api/upload`：raw body + `X-File-Name`

前端 `web/bridge.js` 会自动在 `pywebview.api` 与 `/api/*` 之间切换，
所以桌面窗口与浏览器用的是同一套编辑器 UI。

## 资源中心联动

Lingua Hub 把编辑器挂在 `/studio/`。从管理台单元抽屉打开：

```
/studio/?sid=<系列id>&uid=<单元id>
```

页面会通过 `/api/v1/series/<sid>/units/<uid>/paths` 拿到本地媒体与字幕路径，
自动 `load` + `read_subtitle`；顶栏出现「保存到资源中心」，把当前 LRC
和 `content` 写回原单元（新版本 v2、v3…），不需要再整包导出/导入。

## 怎么用

1. **导入音视频** —— mp3/m4a/wav 等音频，或 mp4/mkv/mov 等视频（自动提取音轨）。
   波形与时长立即读出来。
2. **拿到句子**，四条路任选：
   - **Whisper 转写（生成字幕）**：从零生成。本地 ASR，选好模型和语言后点「生成字幕」。
     程序会自动复用机器上已有的 faster-whisper 与模型缓存（见下）。
   - **套用已有字幕**：按同名规则匹配音频对应的字幕文件。
   - **导入字幕**：手上已有 LRC / SRT / VTT，直接解析，秒出，不需要模型。
   - **静音切句（只出边界）**：ffmpeg 按静音切边界，可再配一份逐行文稿，需要自己填文字。
   - 或者什么都不导入，边听边按「打点」手动录入。
3. **AI 解析（可选）** —— 点顶栏「AI 解析」，对已有句子做清洗、纠错、补译、重新分段。
   - **逐句修正**：句数与时间轴完全不动，只改文字。适合 Whisper 出来的粗结果。
   - **重新分段**：按语义重新断句，时间按字符比例在原有区间内重铺。适合歌词、纯文本。
   - 提示词内置在程序里，可在面板中编辑，改完自动存进 `ai_config.json`。
   - 模型名写简称也行（`dsv41flash` → `deepseek-v4.1-flash`，`hy4flash-free` 直接放行）。
4. **编辑**：波形上拖两端改边界，句表里改文字，右侧实时体检。
5. **AI 丰富（可选）** —— 顶栏「AI 丰富」生成译文、词表（音标/词性/释义）、
   短语、语法、理解题、测验与摘要，写入课程包 `content/`；越界下标、
   原文里不存在的词、非法选项会被丢弃并在结果里给出 warning。
6. **导出**：LRC / SRT / VTT 单文件，或「导出课程包」生成可直接导入 App 的目录和 zip。
   包内 `kind` 为 `single/series`，`contentRef` 是 langstu 结构；视频保留为
   `kind:"video"` 轨道，不再抽成音频后丢弃。

## 快捷键

| 键 | 作用 |
| --- | --- |
| 空格 | 播放 / 暂停 |
| Enter | 在当前时间打点（不在输入框时） |
| Ctrl+Enter | 打点 |
| Ctrl+M | 合并选中句与下一句 |
| Ctrl+K | 在播放头处拆句 |
| Ctrl+E | 导出课程包 |
| Delete | 删除选中句 |
| ↑ / ↓ | 切换选中句 |
| ← / → | 后退 / 前进 1 秒 |
| 输入框内 Enter | 跳到下一行同一列 |

## 结构

```
app.py            桌面壳：窗口、文件对话框、事件转发
server.py         无头 HTTP 入口（python server.py）
lrcstudio/
  engine/         引擎：lrc / align / ai / pack / media / env / enrich
  service/        StudioSession：桌面与 HTTP 共用的业务编排
  transport/http.py  /api/* + /media + SSE
core/             兼容层：re-export lrcstudio.engine（旧 import 不破）
web/              界面（原生 HTML/CSS/JS，无构建；bridge.js 负责传输切换）
tests/            课程包契约与 HTTP 冒烟测试
ai_config.json    AI 服务地址、模型、提示词（首次使用后生成）
output/           导出的课程包
_work/            临时转码/上传目录，可随时删除
```

### AI 解析

走 OpenAI 兼容的 chat 接口，不需要额外 pip 包。默认 provider 是 `ark-plan`（火山方舟 Agent Plan），
`baseUrl = https://ark.cn-beijing.volces.com/api/plan/v3`，chat 路径是 `/chat/completions`（没有 `/v1`），
默认模型 `deepseek-v4.1-flash`。本地网关是可选的 `local` provider，地址从环境变量
`LINGUA_AI_BASE_URL` 读取（例如 `http://127.0.0.1:8787`），默认模型 `hy4flash-free`，不是默认。
管理台「生成教材 / 去广告」读同一份 `ai_config.json`，模型默认同上。

- 面板里的地址、模型、API Key、批大小、提示词都保存在 `ai_config.json`，
  可以直接用编辑器改，也可以在面板里改。`scripts/init-env.ps1` 会从 `ai_config.example.json`
  生成这份文件（API Key 留空）。
- 模型名支持简称：填 `dsv41flash` 会自动匹配 `deepseek-v4.1-flash`，服务上真找不到才报错，
  报错时会列出可用模型。
- 逐句修正按批发送（默认 2000 句一批，配合 80k 字符分块）；某句返回空文本时视为非语音标注并删除。
- 重新分段按字符数切块，返回后按「英文字符 + 中文字符 × 0.7」的权重
  把原时间区间重新铺满，末句终点对齐原末尾。

### 依赖与模型复用

程序自己不带深度学习依赖。启动时会按顺序找已经装好的 faster-whisper：

```
%LRC_STUDIO_DEPS%  →  <程序目录>/deps  →  <上级>/.toolchain/py-deps
                   →  ~/.cache/lingua-forge/deps  →  ~/.cache/lrc-studio/deps
```

模型缓存同理，优先复用已经下过模型的那个目录（`%LRC_STUDIO_HF_HOME%` 可强制指定）：

```
%HF_HOME%  →  <程序目录>/.hf-cache  →  <上级>/.toolchain/hf-cache
           →  ~/.cache/lingua-forge/hf  →  ~/.cache/lrc-studio/hf
```

顶栏的模型下拉会标注哪些已经缓存，没有的会在第一次使用时下载。

课程包产出 `schemaVersion:1` 契约：`course.json` + `index.json` +
`media/` + `subtitles/*.lrc` + `content/*.json`，全部离线可播。

## 说明

### 为什么音频走本地 http

pywebview 5 会把窗口页面挂在 `http://127.0.0.1:<随机端口>` 上。页面是 http
而音频是 `file://` 时，Chromium 会直接拒绝加载（`audio.error.code = 4`），
表现就是「导入后没声音、没有时长、进度条不动」。

所以音频也由程序内的本地服务提供：只绑定 `127.0.0.1`，只放行当前会话里
导入过的文件路径，其它路径一律 403；支持 Range 请求，长音频拖进度不必重下。
退出程序服务即停止。

素材版权请自行确认。本程序只在本机做转写与时间轴生成，不联网、不上传。
