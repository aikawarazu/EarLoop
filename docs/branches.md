# 远端分支台账（2026-12-16 时点快照）

> 采集对象：`git@github.com:aikawarazu/EarLoop.git`，`main@6eb6662`（v0.3.1）。
> 本文数据全部现取，不凭记忆：`git ls-remote --heads origin` 列出远端分支；`git log -1 <tip>` 取最后提交；`git diff --shortstat origin/main...<tip>` 取与 main 的三点差异。
> 结论：远端除 `main` 外只剩 **10 个** `trae/agent-*` 分支；此前已删除 6 个，删除前均验证真实改动已并入 main。

> **时点说明**：这是 2026-12-16 的快照，基线 `6eb6662`。此后本地 `main` 已推进到 `3d4ab4a`
> （v0.3.2 / v0.3.3 与 6 个 OSS 提交）。下表分支数与哈希未在本时点重采；要核对现状请联网重跑
> §1 的命令。测试数字以 [PROGRESS.md](PROGRESS.md) §2 为准。

## 1. 采集方法与口径

```bash
git ls-remote --heads origin
git for-each-ref --format='%(refname:short)' refs/remotes/origin/trae/
git log -1 --format='%h|%ad|%s' --date=short <tip>
git diff --shortstat origin/main...<tip>
git diff --name-only origin/main...<tip>
```

- `origin/main...<tip>` 是「从 merge-base 到分支 tip」的差异，能看到分支自己的改动，不会把 main 后来新增的 v0.2.x/v0.3.1 算进去。
- 初始浅克隆只有 1 个提交，无法算 merge-base；本轮先 `git fetch --unshallow` 补全历史，再取数。浅克隆下直接跑 `git diff --shortstat origin/main..<tip>` 会把 main 的后续改动算成分支差异，口径不对。
- 文件属性按路径与实际内容判定：只有 `.md` 为「仅文档」；只有图片/音视频/二进制为「纯素材」；出现 `.py/.js/.kt/.gradle/.json` 等功能文件为「含代码」。
- 「已并入 main」不只看 `merge-base --is-ancestor`：v0.1.0 的四分支整合是内容级合并（`83721cf`），分支 tip 不是 main 的祖先，但等价改动已在 main。表中同时给出证据。

## 2. 总表

| 分支 | tip | 最后提交标题 | 日期 | 与 main 差异（shortstat） | 内容属性 | 与 main 关系 | 处置建议 |
|---|---|---|---|---|---|---|---|
| `trae/agent-1abc583702c5d821` | `e027457` | `feat: update workspace` | 2026-12-14 | 1 file, +636 | 仅文档 | 未合并；单文件现状梳理 | **归档文档后删** |
| `trae/agent-261a1aa42e8445bd` | `b2544e7` | `feat: update workspace` | 2026-12-15 | 1 file, +134 | 仅文档 | 未合并；根目录分支盘点 | **归档文档后删** |
| `trae/agent-2cd79e28889046d4` | `fb67f57` | `feat: update workspace` | 2026-12-14 | 6 files, +376 / -42 | 含代码 | 内容已并入 main（`83721cf`） | **核对后删** |
| `trae/agent-45c9a53d47e749a1` | `97c21a8` | `Merge remote-tracking branch 'origin/main' into trae/agent-45c9a53d47e749a1` | 2026-12-14 | 27 files, +526 / -28 | 含代码 + 纯素材 | 代码内容已并入 main（`83721cf`）；分支自带 20 个 `.exact.m4a`（约 162 MB） | **核对后删** |
| `trae/agent-60fb445d17a5852c` | `5a69161` | `docs: 记录 EarLoop 当前需求基线` | 2026-12-15 | 1 file, +182 | 仅文档 | 未合并；需求基线 | **归档文档后删** |
| `trae/agent-927f8fbf9e1006a8` | `9a4c654` | `feat: update workspace` | 2026-12-16 | 40 files, +220 | 纯素材（39 图 + 1 报告） | 未合并；v0.1.0 体验巡检 | **归档文档后删** |
| `trae/agent-b193811aa509174a` | `d922633` | `feat: update workspace` | 2026-12-14 | 13 files, +404 / -1504 | 含代码 | 内容已并入 main（`83721cf`） | **核对后删** |
| `trae/agent-bd13f67a6901de70` | `017c502` | `feat: update workspace` | 2026-12-14 | 15 files, +435 | 纯素材（14 图 + 1 报告） | 未合并；浏览器走查记录 | **归档文档后删** |
| `trae/agent-cf2f9a28fe7f436d` | `c1767e9` | `feat: update workspace` | 2026-12-15 | 17 files, +0 / -0 | 纯素材（17 个二进制，约 270 MB） | 未合并；无代码 | **核对后删** |
| `trae/agent-dae7835e1f2d897a` | `5ac2db7` | `feat: update workspace` | 2026-12-14 | 8 files, +285 / -25 | 含代码 | 内容已并入 main（`83721cf`） | **核对后删** |

## 3. 逐条说明

### 3.1 `trae/agent-1abc583702c5d821`

- 内容：`docs/earloop-优化现状与优先级-2026-12-14.md`，636 行。
- 性质：只读梳理，含 Android 可编译性、Hub 安全边界、进度并发、资源面/个人面落地、存储只增不减、版权合规六类问题，以及 P0–P2 建议顺序。
- 状态：未并入 main；内容有价值，但属于「当时的现状」，部分问题已在 v0.1.0–v0.3.1 修掉。
- 处置：把文档归档到 `docs/archive/2026-12/`（或合并进现有工程笔记）后删除分支；不要直接 merge，避免把过时的优先级带回 main。

### 3.2 `trae/agent-261a1aa42e8445bd`

- 内容：根目录 `BRANCH-AUDIT-2026-12-15.md`，134 行。
- 性质：分支盘点报告，含 13 个 ref 的 diff、测试基线与「没有分支实现视频/链接导入链路」的结论。
- 状态：未并入 main；其结论已被本次 `docs/branches.md` 覆盖，但测试数字与逐分支细节仍有参考价值。
- 处置：归档报告后删分支；不要保留根目录散落文件。

### 3.3 `trae/agent-2cd79e28889046d4`

- 内容：`backend/hub/langstu.py`、`store.py`、`pack.py`、`backend/README.md`、`tests/test_langstu.py`、`tests/test_store.py`。
- 性质：Langstu 远程课程包导入健壮化：媒体来源显式化（`local/external/mixed/none`）、单次媒体预算与专辑/单元上限、失败整目录回滚、`status/ok/summary/policy/limits/truncated` 结果五件套。
- 状态：内容已通过 v0.1.0 的四分支整合提交 `83721cf` 进入 main。核对标记：
  - `store.py` 有 `media_delivery`、`_import_package_into`；
  - `langstu.py` 有 `MAX_ALBUMS`、预算与回滚；
  - `backend/tests/test_langstu.py`、`test_store.py` 仍在 main。
- 处置：核对上述标记与测试后删除。该分支的 tip 不是 main 祖先，是内容级合并，不要用 `is-ancestor` 误判为「未合并」。

### 3.4 `trae/agent-45c9a53d47e749a1`

- 内容：27 个文件，其中 20 个 `.attachments/**/*.exact.m4a`（约 162 MB）、7 个后端文件。
- 性质：分支自有提交 `d96763f` 只加了 20 个音频；真正的安全/进度改动在更早的 `04b6518`，包括 `hub/http.py`、`studio_api.py`、`progress.py`、`test_security.py`、`test_progress_concurrency.py`。
- 状态：代码内容已通过 `83721cf` 进入 main。核对标记：
  - `studio_api.studio_roots()` 与 `HubStudioSession._guard()`；
  - `http._same_origin()` 与 Bearer/Origin 校验；
  - `progress.merge_save()` 的进程内锁与唯一临时文件；
  - `backend/tests/test_security.py`、`test_progress_concurrency.py` 在 main。
- 处置：核对后删除；**不要**把 `.attachments` 合并进 main。若需要保留音频样本，另放 NAS/对象存储，不进 git。

### 3.5 `trae/agent-60fb445d17a5852c`

- 内容：`docs/requirements/2026-12-15-earloop-requirements.md`，182 行。
- 性质：需求基线：产品定位、存量改造目标、已完成/待完成、免费存储策略（R2/Pages/B2）、协作与质量约定。
- 状态：未并入 main；其中「链接/视频 → 可学习资源」仍标「待设计」，与当前 `docs/PROGRESS.md`、`docs/product-roadmap.md` 有重叠。
- 处置：归档到 `docs/archive/2026-12/` 或把仍有效的需求合并进现有路线图后删除；避免同一需求出现三份基线。

### 3.6 `trae/agent-927f8fbf9e1006a8`

- 内容：`audit-2026-12-16/` 下 39 张 PNG（库、导入、学习、管理台、离线、慢加载、任务状态等）+ 1 份 `巡检报告-v0.1.0.md`；共 40 文件，约 8.4 MB。
- 性质：纯素材 + 巡检报告；无代码。
- 状态：未并入 main；截图对应 v0.1.0 时点，不能代表 v0.3.1 现状。
- 处置：归档巡检报告（可提炼为工程笔记）后删分支；截图默认不入库，若需要作为对比证据，压缩后放 `docs/` 之外或对象存储。

### 3.7 `trae/agent-b193811aa509174a`

- 内容：Android 版权合规与打包门禁：
  - 删除内置 `data_courses_nce1.json`、`coffeebreakenglish.json`；
  - 新增 `asset-license-whitelist.json`、`lingua-android/docs/removed-builtin-courses.json`；
  - `scripts/check_asset_licenses.py`（132 行）、`pack-app.py` 双门禁；
  - `AboutScreen`/`ImportScreen` 文案与 `CourseParserTest`。
- 状态：内容已通过 `83721cf` 进入 main。核对标记：`lingua-android/app/asset-license-whitelist.json`、`lingua-android/docs/removed-builtin-courses.json`、`pack-app.py` 中的 `check_asset_licenses()` 均存在。
- 处置：核对后删除。当前环境无 JDK 17 + SDK 34，无法跑 `gradlew test`；删除前至少用文件存在性与 `python pack-app.py` 的静态门禁路径核对，Android 构建回归留到有 SDK 的机器。

### 3.8 `trae/agent-bd13f67a6901de70`

- 内容：`review-artifacts/` 下 14 张 JPG + 1 份 435 行体验巡检报告；约 4.2 MB。
- 性质：纯素材 + 报告；无代码。报告覆盖首启、添加资源失败、盲听/听写泄漏、台账时间、删除无确认、管理台导入、Langstu 导入等。
- 状态：未并入 main；部分问题已在 v0.1.0 修复，截图是修复前证据。
- 处置：归档报告后删分支；截图按需保留，不作为仓库资产。

### 3.9 `trae/agent-cf2f9a28fe7f436d`

- 内容：`.attachments/` 下 17 个二进制：11 个 `.exact.m4a` + 6 个视频分卷 zip（`.001`–`.006`），约 270 MB；shortstat 为 0 行变更。
- 性质：纯运行/分享残留，无代码、无文档。
- 状态：未合并；与功能无关。
- 处置：核对无独有可用素材后删除；不要合并。若视频分卷是唯一副本，先转存 NAS 再删。

### 3.10 `trae/agent-dae7835e1f2d897a`

- 内容：`lingua-web/js/app.js`、`core.js`、`learn.js`、`modes.js`、`sync.js`、`css/study.css`、`tests/app-playback.test.js`、`tests/sync.test.js`。
- 性质：修「盲听/听写答案泄漏」、连接状态说谎、添加资源文案、续播/同步细节，并补测试。
- 状态：内容已通过 `83721cf` 进入 main。核对标记：`lingua-web/js/player.js` 的 `oneShotEnd`、`sync.js` 的进度合并、`seek-play-race.test.js` 与 `sync.test.js` 均在 main。
- 处置：核对后删除；该分支的 289 项测试数字已过时，当前网页基线是 321。

## 4. 已删除分支与验证口径

已删除 **6 个**分支，均验证已并入 main。删除前的验证方式：

1. `git merge-base --is-ancestor <tip> origin/main`：为真说明提交已在 main。
2. 非祖先时，用 `git merge-tree --merge-base=<base> origin/main <tip>` 检查合并结果；或按内容标记核对 main 是否已有等价实现。
3. 对纯素材/无自有提交的分支，确认没有独有代码与文档后删除。
4. 删除后用 `git ls-remote --heads origin` 复核剩余分支数。

2026-12-15 的盘点报告明确标为可删的四个是：`trae/agent-864e3575a620a9f4`（落后 1，无自有提交）、`trae/agent-420287afba35f2ce`、`trae/agent-9831793fb744714b`、`trae/agent-e6c478bdbcd7ea8c`（后三个与 main 完全相同）；另有 2 个在同一轮按相同标准清理。它们的共同点是：没有独有功能代码，或真实改动已在 main，删除不丢失可交付内容。

本轮台账只覆盖远端现存的 10 个分支；已删分支不再出现在 `git ls-remote` 中。

## 5. 处置建议与执行顺序

### 5.1 第一批：归档文档（不改代码）

| 分支 | 归档对象 | 目标位置（建议） | 删除前检查 |
|---|---|---|---|
| `1abc583` | `docs/earloop-优化现状与优先级-2026-12-14.md` | `docs/archive/2026-12/` | 文档可读、无密钥/个人路径 |
| `60fb445` | `docs/requirements/2026-12-15-earloop-requirements.md` | `docs/archive/2026-12/` 或并入 `docs/product-roadmap.md` | 与现有路线图去重 |
| `261a1aa` | `BRANCH-AUDIT-2026-12-15.md` | `docs/archive/2026-12/` | 数字标注为当时口径 |
| `927f8fb` | `audit-2026-12-16/巡检报告-v0.1.0.md` | `docs/archive/2026-12/` 或工程笔记 | 截图不入库 |
| `bd13f67` | `review-artifacts/` 报告 | `docs/archive/2026-12/` 或工程笔记 | 截图不入库 |

### 5.2 第二批：删除纯素材

| 分支 | 检查 | 删除命令 |
|---|---|---|
| `cf2f9a2` | 确认 17 个二进制没有唯一副本；视频分卷如需保留先转 NAS | `git push origin --delete trae/agent-cf2f9a28fe7f436d` |
| `927f8fb` / `bd13f67` | 报告已归档；截图无需入库 | `git push origin --delete <branch>` |

### 5.3 第三批：核对后删代码分支

四个代码分支的内容都已通过 `83721cf` 进入 main。删除前逐个核对：

| 分支 | 核对命令/标记 | 回归 |
|---|---|---|
| `2cd79e2` | `grep -n 'media_delivery\|MAX_ALBUMS\|_import_package_into' backend/hub/{store,langstu}.py` | 后端 270 |
| `45c9a53` | `grep -n 'studio_roots\|_same_origin\|def merge_save' backend/hub/{studio_api,http,progress}.py` | 后端 270（含安全/并发用例） |
| `b193811` | `ls lingua-android/app/asset-license-whitelist.json lingua-android/docs/removed-builtin-courses.json`；`grep -n 'check_asset_licenses' pack-app.py` | 有 JDK/SDK 时 `gradlew test` + `pack-app.py` |
| `dae7835` | `grep -n 'oneShotEnd' lingua-web/js/player.js`；`ls lingua-web/tests/sync.test.js` | 网页 321 |

核对通过后：

```bash
git push origin --delete trae/agent-2cd79e28889046d4
git push origin --delete trae/agent-45c9a53d47e749a1
git push origin --delete trae/agent-b193811aa509174a
git push origin --delete trae/agent-dae7835e1f2d897a
```

删除是远端引用删除，不改 main 历史；删除前建议先 `git tag archive/<branch> <tip>` 或把 tip 记进本文件，保留可追溯性。

### 5.4 保留项

本轮 10 个分支均无「必须保留」的独有功能：文档可归档，素材可转存，代码已在 main。若时间窗口不足，优先保留 `b193811`（Android 合规门禁，需 SDK 复核）与 `2cd79e2`（Langstu 导入），其余先处理。

## 6. 附：原始数据

`git ls-remote --heads origin`（2026-12-16）：

```text
6eb6662c4c0b66a7d8ecd57c34235b01d0e798d182715183cd7f197a5d062edd  refs/heads/main
e0274577a3b5297d2767d7f30c53f24db0c406e3d663b63b3c0fb7e74e526171  refs/heads/trae/agent-1abc583702c5d821
b2544e7d06a6ee75e4d5285f92a9614be23ca63fa04e6f9283831d11480f1ba1  refs/heads/trae/agent-261a1aa42e8445bd
fb67f57d2abff1186247c30c29b0c07ad697573cd23a1ed6c60490657c57da9f  refs/heads/trae/agent-2cd79e28889046d4
97c21a8abc6d9be97fe67a9ffc2b7383fc3efbf97c2134482688227a5445d614  refs/heads/trae/agent-45c9a53d47e749a1
5a6916122bb789c585d0fd4c31bad7dc825303bc919cc8c5c22e2d66cfb02978  refs/heads/trae/agent-60fb445d17a5852c
9a4c65428ec84051e7f43075b4d5bfe9d76b33245fa794e1b24669ae316deb7d  refs/heads/trae/agent-927f8fbf9e1006a8
d922633c7de86cc5e6b85212b5611106a6c6ee66dcd6e9d5554fd4ccdcb83f91  refs/heads/trae/agent-b193811aa509174a
017c502da060a685e3cedac4da7a45e89dfb0ad112bb752a024a3611a772d1ba  refs/heads/trae/agent-bd13f67a6901de70
c1767e96cac5e4415797259c91e3ca492cb77bb46e3409d5ef990179454c3b11  refs/heads/trae/agent-cf2f9a28fe7f436d
5ac2db764661c0244efadfa7b58a7364c564415408ab8c3b8f9abde6de935117  refs/heads/trae/agent-dae7835e1f2d897a
```

`git diff --shortstat origin/main...<tip>`：

```text
1abc583  1 file changed, 636 insertions(+)
261a1aa  1 file changed, 134 insertions(+)
2cd79e2  6 files changed, 376 insertions(+), 42 deletions(-)
45c9a53  27 files changed, 526 insertions(+), 28 deletions(-)
60fb445  1 file changed, 182 insertions(+)
927f8fb  40 files changed, 220 insertions(+)
b193811  13 files changed, 404 insertions(+), 1504 deletions(-)
bd13f67  15 files changed, 435 insertions(+)
cf2f9a2  17 files changed, 0 insertions(+), 0 deletions(-)
dae7835  8 files changed, 285 insertions(+), 25 deletions(-)
```
