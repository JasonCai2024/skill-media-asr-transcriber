---
name: skill-media-asr-transcriber
slug: skill-media-asr-transcriber
displayName: 通用媒体口播转录助手
version: 1.1.0
summary: 输入媒体文件直链或平台分享链接，调用 ServiceHub 付费轮转 ASR 接口产出口播转录文案与逐句时间戳。
license: MIT
description: 将媒体文件直链或平台内容分享链接转为口播转录文案（可选逐句时间戳）。适用于提取视频/音频原声口播、拆解开场 Hook 与结尾 CTA、做字幕对齐或文案二创素材准备。当用户给出媒体直链、视频分享链接、音频文件链接并要求"提取口播/转录/文案/逐字稿"时使用。
disable-model-invocation: true
user-invocable: true
argument-hint: [media-url-or-share-link]
---

# 通用媒体口播转录助手 (Media ASR Transcriber)

## Goal

输入一个**媒体文件直链**或**平台内容分享链接**，输出该媒体的**口播转录文案**，并可选输出**逐句时间戳**。

本技能只负责「口播转录」这一件事：

- **不做**：抓评论、做博主画像、算互动指标、建模选题
- **不做**：在 ServiceHub 服务器侧建立视频档案（不依赖其视频索引）
- **只做**：解析出可被外部抓取的媒体直链 → 交给 ServiceHub 付费轮转 ASR（`/api/asr/paid-rotation`）→ 产出转录文案

**平台无关设计**：ASR 层完全不关心来源平台，只吃 `media_url`。任何能拿到公开媒体直链的来源都可转录——抖音、B 站、小红书、视频号、自有 OSS/CDN、本地对象存储公链等。

## Required Inputs

| 输入类型 | 示例 | 处理方式 |
| :--- | :--- | :--- |
| **① 媒体文件直链**（最通用） | `https://xxx.com/a.mp4`、`.../b.mp3`、`.../c.m4a` | **直接送 ASR**，不做任何解析，任何平台皆可 |
| **② 抖音分享链接** | `https://v.douyin.com/xxx/`、分享口令文本 | 走抖音解析器（OpenCLI）换直链 |
| **③ 抖音视频页 / aweme_id** | `https://www.douyin.com/video/...`、19 位数字 | 同上 |
| ④ 其他平台分享页 | B 站/小红书/视频号等页面 URL | 当前**未实现专用解析器**，会明确提示改传直链 |

> 支持识别的媒体扩展名：`.mp4/.m4v/.mov/.mkv/.webm/.flv/.mp3/.m4a/.aac/.wav/.ogg/.opus/.wma/.aiff/.flac`

运行环境依赖：

| 依赖 | 用途 | 缺失时的降级 |
| :--- | :--- | :--- |
| ServiceHub 凭证 | 调用付费轮转 ASR | 缺失则直接报错退出，不做匿名尝试 |
| `ffmpeg` | OSS 兜底时抽取音轨 | 缺失时直接上传原始媒体，ASR 侧仍可抽音轨 |
| `opencli` | **仅抖音链接需要**；直链输入完全不需要 | 抖音链接改走 `--allow-servicehub-resolve` |

凭证读取优先级：命令行参数 → 环境变量 / `.env` → 本技能 `data/credentials.json` → 兼容读取 `skill-douyin-media-assistant/data/credentials.json`。

## Workflow

```mermaid
flowchart TD
    In["输入"] --> Judge{"输入类型判定"}
    Judge -->|"媒体文件直链"| Direct["②-A 直接使用（平台无关）"]
    Judge -->|"抖音分享链接/ID"| DY["②-B 抖音解析器：OpenCLI 取直链"]
    Judge -->|"其他平台页面"| Unsup["明确提示：请改传媒体直链"]
    DY -->|"失败且允许"| SH["②-C ServiceHub 抖音解析（可选）"]
    Direct --> ASR["③ 直连 ASR /api/asr/paid-rotation"]
    DY --> ASR
    SH --> ASR
    ASR -->|成功| Out["⑤ 输出：文案 + 逐句时间戳"]
    ASR -->|403 / 超时| OSS["④ OSS 兜底：下载(Referer) → ffmpeg → 上传 → OSS 直链重试"]
    OSS -->|成功| Out
    OSS -->|失败| Fail["返回失败原因与 attempts 链路日志"]
```

### 步骤 1 · 输入判定
先判断是否已是媒体文件直链（按扩展名正则）。是则直接进入 ASR，**不经过任何平台解析器**——这是跨平台通用路径。

### 步骤 2 · 取媒体直链（仅在需要时）
- **抖音**：`opencli douyin video {aweme_id} -f json` → `video_url`，驱动本地已登录 Chrome，0 API 消耗、0 风控
- **抖音兜底**：`/api/video/douyin-data` → `audio_addr` 首条（需显式 `--allow-servicehub-resolve`）
- **其他平台**：未实现解析器时**如实报错并提示改传直链**，不做无效尝试

### 步骤 3 · 调用付费轮转 ASR
以 `media_url` 调用 `POST {base_url}/api/asr/paid-rotation`，**超时须放宽到 900 秒**。

### 步骤 4 · OSS 兜底（仅在直连失败时）
媒体直链对第三方抓取器可能不可达（`FILE_403_FORBIDDEN` 或任务超时）。此时：

1. 本地下载媒体（抖音需带 `Referer: https://www.douyin.com/`）
2. `ffmpeg -ac 1 -ar 16000 -b:a 32k` 抽取音轨为 mp3
3. `POST {base_url}/api/oss/upload-audio` 上传，取得 `oss_url`
4. 以 `oss_url` 作为 `media_url` 重调 ASR
5. 结束后调用 `/api/oss/delete-audio` 清理临时文件

## Decision Rules

| 情形 | 决策 |
| :--- | :--- |
| 输入是媒体文件直链 | **直接送 ASR**，跳过所有平台解析 |
| 输入是抖音分享链接/口令 | 展开短链 → 取 `aweme_id` → OpenCLI 取链 |
| 输入是其他平台分享页 | 明确报「该平台未实现解析器，请改传媒体直链」，不假装支持 |
| OpenCLI 不可用（抖音） | 提示加 `--allow-servicehub-resolve` |
| 直连 ASR 返回 403 / 超时 | 自动走 OSS 兜底，不需要用户干预 |
| 需要逐句时间戳 | `--format sentence_timestamps`（默认） |
| 只要纯文本 | `--format plain_text` |
| 批量处理多个媒体 | **一次只处理一个**；多条请循环调用 |
| 积分不足 | 直接告知用户，**不自行重试刷接口** |
| 需要「AI 规整稿」或「摘要」 | **本技能不提供**，请改用 `skill-douyin-media-assistant` 的 `text --type arr / sum` |

## Output Requirements

标准输出为 UTF-8 JSON：

```json
{
  "success": true,
  "platform": "douyin",
  "aweme_id": "7710153312460492075",
  "title": "视频标题",
  "media_source": "opencli",
  "media_url": "<实际使用的媒体直链>",
  "task_id": "<ASR 任务号>",
  "audio_duration_seconds": 172.827,
  "processing_time": 22.79,
  "transcript_format": "sentence_timestamps",
  "transcribed_text": "完整转录文本...",
  "transcript_segments": [
    { "text": "第一句", "begin_time": 0, "end_time": 2006 }
  ],
  "attempts": [ { "step": "asr-direct", "ok": true } ]
}
```

`platform` 取值：`douyin` / `bilibili` / `xiaohongshu` / `kuaishou` / `weibo` / `youtube` / `unknown`。

失败时 `success` 为 `false`，给出 `error`（`missing_credentials` / `invalid_input` / `media_url_unresolved` / `asr_failed`）、`message` 与完整 `attempts` 链路日志。

传 `--output-md <路径>` 时额外落盘 Markdown（全文 + 逐句时间轴）。

## Validation

1. `success` 为 `true`
2. `transcribed_text` 非空
3. `audio_duration_seconds` 与媒体总时长量级一致（误差应在数秒内）
4. 若返回 `transcript_segments`，时间轴应单调递增，末段 `end_time` 接近 `audio_duration_seconds`
5. `attempts` 中至少一条 `ok: true`

任一项不满足即判失败，**如实上报失败原因，不要把空结果当作成功**。

## Fallback

| 失败点 | 兜底 |
| :--- | :--- |
| 输入是媒体直链但抓取不到 | 走 OSS 兜底（下载 → ffmpeg → OSS → 重试） |
| 抖音 OpenCLI 不可用 | `--allow-servicehub-resolve` 走 ServiceHub 解析 |
| 其他平台无解析器 | 明确报错，提示改传媒体直链 |
| 媒体直链 403 / 超时 | 本地下载 → ffmpeg → OSS 上传 → OSS 直链重试 |
| ffmpeg 不可用 | 直接上传原始媒体文件 |
| OSS 上传失败 | 返回 `asr_failed`，附 `attempts` 日志 |
| 凭证缺失 | 返回 `missing_credentials`，提示配置方式 |

## Examples

### 例 0 · 任意平台的媒体直链（最通用）

```bash
python scripts/media_asr.py "https://your-cdn.com/audio/interview.mp3"
```

### 例 1 · 抖音分享口令

```bash
python scripts/media_asr.py "7.12 复制打开抖音，看看【某某的作品】... https://v.douyin.com/xxxxxx/ ..."
```

### 例 2 · 只要纯文本

```bash
python scripts/media_asr.py "https://www.douyin.com/video/7710153312460492075" --format plain_text
```

### 例 3 · OpenCLI 不可用时启用 ServiceHub 解析

```bash
python scripts/media_asr.py "https://www.douyin.com/video/7710153312460492075" --allow-servicehub-resolve
```

### 例 4 · 顺带落盘 Markdown

```bash
python scripts/media_asr.py "https://your-cdn.com/a.mp4" --output-md "./out/transcript.md"
```

### 例 5 · 对 AI 助理说的话

- 「把这段音频转录成文字：`<直链>`」
- 「把这个抖音视频的口播转录出来：`<链接>`」
- 「提取这条视频的逐字稿，带时间戳：`<链接>`」
- 「我要这个视频每一句的时间点，方便定位开场 Hook：`<链接>`」

## Extension Notes

新增平台解析器时的扩展点（`scripts/media_asr.py`）：

1. `PLATFORM_PATTERNS`：追加平台域名特征正则
2. 新增 `resolve_{platform}_via_xxx()` 函数，入参为平台内容标识，返回 `{"ok", "media_url", "title"}`
3. 在主流程「步骤 1-B」处按 `platform` 分派

ASR 层（`call_paid_rotation`）与 OSS 兜底层无需任何改动。
