# Changelog

本文件记录本 skill 的所有用户可见变更。格式参考 [Keep a Changelog](https://keepachangelog.com/zh-CN/1.1.0/)，
版本号遵循 [语义化版本 2.0.0](https://semver.org/lang/zh-CN/)。

## [Unreleased]

### 新增
- 待补充

## [1.1.0] - 2026-11-29

### 调整
- **技能更名：`skill-douyin-asr-transcriber` → `skill-media-asr-transcriber`**，定位从「抖音视频口播转录」升级为「通用媒体口播转录」。ASR 层本就只吃 `media_url`、与来源平台无关，更名后语义与能力对齐。
- **执行脚本更名**：`scripts/douyin_asr.py` → `scripts/media_asr.py`
- **输入处理泛化**：先判定是否为媒体文件直链（`.mp4/.m3u8/.mp3/.m4a/.wav` 等），是则**直接送 ASR**、完全跳过平台解析器；平台分享链接才进入对应解析器分派。
- **新增平台识别与插件式解析器分派**：`PLATFORM_PATTERNS` 识别 `douyin` / `bilibili` / `xiaohongshu` / `kuaishou` / `weibo` / `youtube` / `unknown`；抖音为内置解析器，其余平台在未实现专用解析时**明确报错并提示改传媒体直链**，不做无效尝试。
- **输出结构新增 `platform` 字段**，标识识别到的来源平台。
- **环境变量新增通用名** `MEDIA_ASR_USERNAME` / `MEDIA_ASR_PASSTOKEN`；旧名 `DOUYIN_ASR_*` 保留为兼容读取。
- opencli 依赖降级为「**仅抖音链接需要**」，媒体直链路径无需任何浏览器依赖。

## [1.0.0] - 2026-11-29

### 新增
- 初始版本发布
- 输入抖音视频分享链接 / 视频页 URL / `aweme_id`，输出口播转录文案
- 走 ServiceHub 付费轮转 ASR（`/api/asr/paid-rotation`），**不依赖 ServiceHub 侧视频索引**，无需先建档
- 支持逐句时间戳（`sentence_timestamps`）与词级时间戳（`word_timestamps`），可选导出 Markdown
- 三段取链降级：OpenCLI 本地 Chrome 取链 → ServiceHub 解析（可选）→ 本地下载转 OSS 直链
- OSS 兜底链路：本地下载（带 Referer）→ ffmpeg 抽音轨 → `/api/oss/upload-audio` → 以 OSS 直链重试 ASR → `/api/oss/delete-audio` 清理
- 凭证读取优先级：命令行参数 → 环境变量 / `.env` → 本技能 `data/credentials.json` → 兼容读取 `skill-douyin-media-assistant` 的凭证
- 链路可观测性：输出 `attempts` 逐步日志，失败时明确报告断点环节

### 调整
- 短链解析前置：分享口令与 `v.douyin.com` 短链本身不含 `aweme_id`，改为先跟随 302 重定向展开后再提取 ID

[Unreleased]: https://github.com/JasonCai2024/skill-media-asr-transcriber
[1.1.0]: https://github.com/JasonCai2024/skill-media-asr-transcriber/compare/v1.0.0...v1.1.0
[1.0.0]: https://github.com/JasonCai2024/skill-media-asr-transcriber/releases/tag/v1.0.0
