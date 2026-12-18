# 工程经验索引

本目录记录可复用的排查过程、根因结论和验证命令，供后续同类问题快速定位。

## ASR 句界与播放器 seek

- [2026-12-02：u061 ASR 边界对齐、三端 seek 与智能合并同句](./asr-boundaries-and-playback/2026-12-02-u061-asr-boundaries-and-playback.md)
  - 关键词：`ASR`、`faster-whisper`、`VAD 参数`、`log_prob_threshold`、`词级时间戳`、`句界`、`音频能量谷值`、`seeked`、`Range/206`、`MP3`、`智能合并同句`
  - 适用场景：字幕句首串音、点击句子听到上一句尾巴、当前句被提前截断、ASR 分句过碎/过粗、生成教材 merge 阶段异常

## 使用约定

1. 文章中的路径默认相对于工作区 `C:\Users\<user>\workspaces\langua`。
2. 涉及 API Key 的配置只记录“已配置/未配置”，不记录密钥明文。
3. 实验产物位于 `data/`，线上课程与生产代码是否改动会在文章开头明确标注。
4. 复现命令均使用绝对路径，便于在不同终端直接运行。
