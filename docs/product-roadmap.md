# EarLoop 改进路线图（v0.3.3 + OSS 提交基线）

> 本文承接两轮人工体验巡检（v0.2.1 / v0.2.2）与 v0.2.3 起新增的自动化体验回归，
> 只列**还没做**的事，以及做之前必须满足的外部条件。
> 已完成项不再重复排期，只在文末留一份对照，避免同一问题被反复提出。
> 测试数字以 [docs/PROGRESS.md](PROGRESS.md) §2 的实测表为准；本文数字只在基线变动时同步。

## 0. 当前基线

- 代码版本：`main@3d4ab4a`（2026-12-18）；已发布到 v0.3.3，之后是 OSS / Android 提交。
- 回归口径（发布前必须全绿，数字见 PROGRESS.md §2）：
  - Hub：`python -m unittest discover -s backend/tests -t .`（322 个用例）
  - 网页端：`node --test lingua-web/tests/*.test.js`（329）
  - 字幕台：`cd lrc-studio/tests && PYTHONPATH=.. python -m unittest discover -s . -t . -p "test_*.py"`（82）
  - 体验回归：`python scripts/ux-smoke.py`（真 Hub + headless Chrome，默认 84 项）
- 体验回归覆盖：390 / 640 / 768 / 844（横屏）/ 1024 / 1100 / 1280 七档视口下的横向滚动、
  学习页舞台 16:9（含桌面档）、控制区可见性与触控目标尺寸、续播落位，
  一次真实的「添加课程」导入，warm ⇄ paper 主题切换，以及断网刷新后的
  Service Worker 预缓存完整性与已缓存内容播放。
- 体验回归**不覆盖**：弱网限速、键盘与读屏、Android 端、公网签名与 HLS。
  这些是下面要排期的部分。

工作量用 S / M / L 表示**改动面**，不是日历时间：

| 级别 | 含义 |
|---|---|
| S | 单文件或单模块，改完跑现有测试即可 |
| M | 需要动 2–4 个文件、补测试或改一处接口 |
| L | 跨端或跨层，需要联动 Android / Hub / 部署，且依赖外部环境 |

---

## 1. P0：不依赖外部条件，应该先做

P0-1 / P0-2 / P0-3 已在 v0.2.4 完成，做法与取舍见 §6。以下是仍未闭环的 P0 项。

### P0-4 信息架构收敛

- **现状与差距**：v0.3.3 已删掉学习页顶栏/底栏冗余的返回与首页按钮，品牌字标是唯一回首页入口，
  `ux-smoke.py` 有对应断言。剩下的差距：学习页「目录」同时在顶栏 `#btn-catalog` 和左侧栏；
  顶栏右侧仍叠着「方法 / 台账 / 帮助 / 设置 / 更多（管理台）」五个按钮，窄屏靠媒体查询重排。
- **做法**：先做一张入口清单（功能 → 入口位置 → 是否主路径），
  再把低频入口收进「更多」，保留一条主路径；不改数据与接口。
- **工作量**：M（HTML/CSS + 交互测试）。
- **依赖**：无外部条件；需要先和产品/设计确认主路径，属于决策项而非纯技术项。
- **验收**：入口清单定稿；学习页顶栏按钮数量下降且关键动作仍一键可达；
  `ux-smoke.py` 七档视口仍全 PASS。

---

## 2. P1：需要跨端或外部环境

### P1-1 Android 公网访问令牌

- **现状与差距**：Hub 在 `--public` 模式下要求令牌（`Authorization` / `X-Lingua-Token`
  或签名 Cookie），网页端已实现；Android 的 `data/net` 统一经 `LanNet.baseUrl`
  拼地址，没有携带令牌的通道，公网模式下会读不到课程库与进度。
- **做法**：在 Android 设置页增加「访问令牌」输入（保存到应用私有存储，
  不进日志、不导出），统一在 `LanNet` / `ProgressSync` / 课程下载请求里加
  `X-Lingua-Token`；令牌失效时给出可操作的提示。后端接口不变。
- **工作量**：M（Android 网络层 + 设置页 + 打包）。
- **外部条件**：JDK 17 + Android SDK 34；改动后必须用
  `python pack-app.py --notes "..."` 发版，不能只改源码。
- **依赖**：需先与后端确认令牌头与 401 语义保持现状。
- **验收**：公网模式下 Android 能登录式读取课程库、拉取媒体与同步进度；
  局域网模式行为不变；`gradlew test` 与打包产物可用。

### P1-2 部署自动化

- **现状与差距**：仓库根只有 Windows 的 `start-all.bat` / `restart-all.bat` /
  `start-hub.bat` / `start-studio.bat`；Linux/macOS 需要手敲
  `python backend/run.py --port 31366` 与 `python lrc-studio/server.py --port 8790`。
  没有 CI，三套测试和体验回归都靠手工跑。
- **做法**：
  1. 补 `scripts/dev.sh`（启动/停止 Hub + Studio）与 systemd 或容器示例；
  2. 加一条 CI 流水线：后端、网页、字幕台三套测试 + `ux-smoke.py`；
  3. 发布流程脚本化（打 tag、跑测试、生成 release notes）。
- **工作量**：M–L（脚本 + CI 配置）。
- **外部条件**：CI runner 需要 Python 3.10+、Node 18+、ffmpeg、带 H.264 解码的
  headless Chrome；公网部署演练需要**域名 + TLS**。
- **依赖**：P0-1 的 SW 校验测试并入同一条流水线收益最大。
- **验收**：Linux/macOS 一条命令起停；CI 上三套测试与 `ux-smoke.py` 全绿；
  发布只需一条命令。

### P1-3 HLS 分片

- **现状与差距**：当前媒体是整文件 + Range/206（`.exact.m4a` / MP4），
  `docs/deployment/public-access.md` §4.4 已写清 HLS 设计，但 Hub 没有切片、
  课程包没有清单字段，网页与 Android 也没有切换逻辑。大课在移动网络下首播慢。
- **做法**：Hub 侧用 ffmpeg 生成 fMP4 分片（`init.mp4` + `seg-*.m4s`）与
  `.m3u8`，课程包增加 `hls` 字段作为可选轨；客户端按能力选择 HLS 或整文件，
  HLS 不可用时回退现有 Range 播放；签名只签清单，分片用长缓存。
- **工作量**：L（Hub + 网页 + Android 三层）。
- **外部条件**：对象存储/CDN 与**域名**用于真实验证；网页端若不自己写
  MSE 播放器，需要引入 `hls.js` 这类库，**必须先经架构师同意**（当前约定是
  无第三方框架、无构建）；Android 的 Media3 原生支持 HLS。
- **依赖**：P1-2 的部署与 CDN 验证环境；先做纯音频课的分片试点。
- **验收**：大课首播时间下降；断网/弱网可回退整文件；签名过期与 CDN 缓存行为有测试。

---

## 3. P2：需要采购/账号或明确不做的项

### P2-1 公网 CDN 接入（对象存储直发已完成）

- **已完成**：OSS 存储抽象、客户端直连课程资源、Release 发布 + Catalog 指针、资源 GC、
  ASR/ffmpeg/模型依赖缓存到 OSS，均已落地并实测通过；Hub 在 `local` 模式下行为不变。
  详见 `docs/oss-migration.md`。
- **待做**：公网 CDN 域名、证书、跨域与 `Range` 暴露头配置，以及真实设备跨网播放验证。
- **工作量**：S（存储侧已就绪，只剩外部接入与验证）。
- **外部条件**：CDN、域名、证书。
- **依赖**：P1-2（公网演练）。

### P2-2 体验回归矩阵继续扩展

- 已在 v0.2.4 落地：主题切换（P0-2）、离线刷新（P0-1）、640/1100/横屏（P0-3）。
- 仍可继续加：弱网限速、键盘可达性、读屏基础检查。
- **工作量**：S–M，按项追加。
- **外部条件**：无。
- **验收**：每新增一项，都在 README 的失败原因表里补一条。

### P2-3 明确不做

- 不做 DRM、转码农场、账号体系与多租户（与「本地优先、单用户」定位冲突）。
- 不为了 HLS 引入打包器；若必须引入运行库，先走架构评审。

---

## 4. 建议执行顺序

```text
P0-1 SW 清单自动化 ─┐（v0.2.4 已完成）
P0-2 主题统一 ──────┤（v0.2.4 已完成）
P0-3 移动/平板细节 ─┘（v0.2.4 已完成）──> P2-2 回归矩阵继续扩展

P0-4 信息架构 ──>（需要产品/设计确认主路径）

P1-1 Android 令牌 ──>（需要 JDK/SDK，独立发版）

P1-2 部署自动化 ──> P1-3 HLS ──> P2-1 对象存储/CDN
                         ↑
                   需要域名/存储/CI runner
```

- P0-4 需要产品决策，可与其它项并行讨论；它不影响已经落地的离线与主题断言。
- P1-1 与 P0 系列互不依赖，有 Android 构建环境时可并行。
- P1-3 必须等 P1-2 的部署与 CDN 验证环境，否则只能做「本地能播」的半成品。

---

## 5. 外部条件清单

| 条件 | 影响的项 | 说明 |
|---|---|---|
| JDK 17 + Android SDK 34 | P1-1 | 构建 APK；改动必须走 `pack-app.py` 发版 |
| 带 H.264/AAC 的 headless Chrome + ffmpeg + Node 18+ | P1-2、P2-2 | CI runner 需要与 `scripts/ux-smoke.py` 相同的能力 |
| 域名 + TLS 证书 | P1-2、P1-3、P2-1 | 公网模式、HLS 清单、CDN 回源都需要 https |
| 对象存储桶（S3/R2/OSS）与 CDN | P1-3、P2-1 | 分片存储、长缓存、跨域与 Range 配置 |
| 架构评审 | P1-3 | 网页端引入 HLS 播放库会触碰「无第三方框架、无构建」约定 |

---

## 6. 对照：已完成，不重复排期

| 版本 | 已固化 |
|---|---|
| v0.2.1 | 390 宽手机首屏重排：舞台 16:9、底栏 7 列网格、顶栏不再横滑 |
| v0.2.2 | 641–1100 平板档舞台 16:9；续播落位后时间/进度条/当前句同步；可访问性补强 |
| v0.2.3 | `scripts/ux-smoke.py` + `scripts/check-ux.sh`：真 Hub 导入、四档宽度、失败截图、CI 退出码；本文档 |
| v0.2.4 | P0-1 `scripts/gen-sw-shell.js` 生成/校验 SW 清单（缓存名改为内容哈希，补回 `plan.js` / `plan-ui.js`）+ `sw-shell.test.js`；P0-2 主题变量收敛到 `theme-warm.css`（warm / paper，`slate` 归一为 `warm`，删除不可达的 `midnight`，修掉未声明的 `--muted`）+ `theme-tokens.test.js`；P0-3 桌面档舞台回到 16:9、≤960 触控目标 ≥40px、换行底栏封顶、回归矩阵加 640/1100/844×390；顺带修掉 `mergeEpisode` 覆盖 `idb:` 媒体引用导致断网刷新退回网络地址的离线 bug |

已完成项如果回归，优先看对应测试：网页端
[style-unification.test.js](../lingua-web/tests/style-unification.test.js)、
[seek-play-race.test.js](../lingua-web/tests/seek-play-race.test.js)、
[sw-shell.test.js](../lingua-web/tests/sw-shell.test.js)、
[theme-tokens.test.js](../lingua-web/tests/theme-tokens.test.js)，
以及 [ux-smoke.py](../scripts/ux-smoke.py) 的七档视口、主题与离线断言。

### v0.2.4 的取舍记录

- **P0-1**：不引入打包器，改为 `scripts/gen-sw-shell.js` 从 `index.html` + manifest 图标
  推导清单，写回 `sw.js` 的 `sw-shell:begin/end` 生成块；缓存名换成清单内容哈希
  （`lingua-shell-<8 位>`），改任何前端文件都会自动换缓存名。清单条目仍保持
  「按 index.html 引用顺序」，方便人工对照。
- **P0-2**：只保留两档可达主题 `warm` / `paper`，不把 `midnight` 接入切换按钮——
  它只有一套变量、没有组件级适配，接上去会得到半成品深色界面；
  老版本存下的 `slate` 在 `LModes.setTheme` 里归一到 `warm`，避免出现无变量的档位。
  `study.css` 只保留组件级 paper 覆盖，调色板统一在 `theme-warm.css`。
- **P0-3**：桌面档 16:9 用 `calc((100dvh - 420px) * 16 / 9)` 定宽（预留顶栏 / 当前句卡 / 底栏），
  420 是实测的固定 chrome 高度；改顶栏或底栏高度时要同步这个常数，`ux-smoke.py`
  的 1280 档断言会立刻发现。触控目标只放大按钮本体，标签字号反而压小，避免底栏变高。
