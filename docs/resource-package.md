# 资源包契约（.linguapack）

> 状态：设计已确认（2026-12-04）。本文描述格式与流转，不包含任何具体资源。

## 1. 定义

一个资源包是一个自描述目录，可原样复制、可 zip、可 Git 管理：

```
<package>/
  manifest.json          # 身份、版本、文件清单、许可、派生来源
  series.json            # 系列结构与单元摘要
  episodes/<uid>.json    # 单元详情：轨道、字幕引用、教材引用
  subtitles/*.lrc        # 多版本，不可变
  content/<uid>.json     # 语言点，可选
  media/<tid>.<sha8>.m4a # 内容寻址，按媒体类型使用正确扩展名
  LICENSE                # 由用户填写，工具不预设
  README.md              # 由用户填写，工具不预设
```

## 2. manifest.json

| 字段 | 用途 |
|---|---|
| `schemaVersion` | 格式版本 |
| `kind` | 固定 `lingua-resource` |
| `id` / `namespace` | 全局稳定身份，防止不同来源 id 撞车 |
| `version` | 语义化版本，给人看、用于发布说明和回滚 |
| `rev` | 内容摘要，给增量同步与 `If-None-Match` 用 |
| `files[]` | `{path, sha256, size, mime}`，逐文件身份与完整性 |
| `license` / `source` | 用户自填的元数据，工具不解释、不预置 |
| `derivedFrom` | 上游 `{url, rev}`，可选；用于派生与更新提示 |
| `bytes` | 总字节数，供下载前提示 |

三个版本信息各司其职，不可互相替代：
- 哈希相同 = 同一份文件（去重、校验）；
- `rev` 变化 = 需要同步（增量）；
- `version` 变化 = 一次发布（人可读）。

## 3. A → B 复制

| 方式 | 适用 | 机制 |
|---|---|---|
| URL 订阅 | A 已公开发布 | B 粘贴 manifest URL，只下本地没有的 blob |
| 资源卡 / 二维码 | 手机之间 | 卡片 = 元信息 + 三个动作：网页学习 / 复制地址 / 加入我的资源库 |
| 离线包 | 无网络 | `.linguapack.zip`，导入时按 sha256 去重 |
| 局域网互拷 | 同 WiFi | mDNS 发现对端，勾选后按 sha256 只传差量 |

派生：B 修改后发布，`derivedFrom` 指向 A 的 `{url, rev}`。上游更新只提示，
JSON 冲突由 B 自行决定；媒体按 sha 自动复用。

## 4. 迁移与备份

- `migrate`：从当前 `data/courses/`、旧 zip / `course.json`、Langstu 清单迁入；先 `--dry-run`。
- `backup`：个人数据 JSON + 订阅的 manifest URL 列表 + 本地媒体目录。
- `restore`：先预览差异，再写入。

## 5. 硬约束

- 发布到公网前必须跑 `python backend/check_audio.py --fix`；裸 MP3 不得出现在 `files[]` 的媒体项里。
- 字幕与教材随发布版本一起走，不单独拆成另一套服务。
- 产品与内容无关：工具只处理结构与校验，不内置、不分发任何教材。
