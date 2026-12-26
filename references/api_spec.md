# ServiceHub 付费轮转 ASR 接口规范（抖音口播转录）

> 本文件记录 `skill-media-asr-transcriber` 实际调用的接口细节与实测约束，供后续维护与排错参考。

---

## 1. 付费轮转 ASR `/api/asr/paid-rotation`

### 请求

- **方法**：`POST`
- **地址**：`https://www.ccailab.top/api/asr/paid-rotation`
- **Content-Type**：`application/json`
- **超时**：**900 秒**（处理耗时随音频时长增长）

```json
{
  "username": "<ServiceHub 用户名>",
  "passtoken": "<ServiceHub 密码或 passtoken>",
  "provider": "aliyun",
  "model": "paraformer-v2",
  "media_url": "<待识别音视频的公开可访问直链>",
  "deduct_points": true,
  "transcript_format": "sentence_timestamps"
}
```

### 字段说明

| 字段 | 必填 | 说明 |
| :--- | :--- | :--- |
| `username` | 是 | ServiceHub 账号 |
| `passtoken` | 是 | 密码或 passtoken |
| `provider` | 否 | ASR 服务商，默认 `aliyun` |
| `model` | 否 | ASR 模型，默认 `paraformer-v2` |
| `media_url` | 是 | 待识别媒体的公开可访问直链 |
| `deduct_points` | 否 | 是否扣积分，默认 `true` |
| `transcript_format` | 否 | `plain_text` / `sentence_timestamps` / `word_timestamps`，默认 `sentence_timestamps` |

### 响应

```json
{
  "code": 200,
  "message": "处理成功",
  "data": {
    "task_id": "4d453698-99a7-4a1c-b693-f0fde636fdcb",
    "transcribed_text": "完整转录文本...",
    "transcript_format": "sentence_timestamps",
    "transcript_segments": [
      { "text": "这个帖子多大？", "begin_time": 0, "end_time": 2006, "speaker_id": null }
    ],
    "audio_duration_seconds": 172.827,
    "processing_time": 22.797651
  }
}
```

### 计费

按音频时长计费：`duration_seconds * cost_per_second * multiplier`。

---

## 2. OSS 临时文件 `/api/oss/upload-audio` 与 `/api/oss/delete-audio`

### 2.1 上传

- **方法**：`POST`（multipart/form-data）
- **地址**：`https://www.ccailab.top/api/oss/upload-audio`

| 字段 | 类型 | 说明 |
| :--- | :--- | :--- |
| `username` | text | ServiceHub 账号 |
| `passtoken` | text | 密码或 passtoken |
| `filename` | text | 文件名 |
| `audio_file` | file | 二进制内容 |

响应：

```json
{ "success": true, "data": { "oss_url": "https://temp-video-sub.oss-cn-chengdu.aliyuncs.com/xxx.wav", "object_name": "xxx.wav" } }
```

### 2.2 删除

- **方法**：`POST`
- **地址**：`https://www.ccailab.top/api/oss/delete-audio`
- **请求体**：`{ "username": "...", "passtoken": "...", "oss_url": "..." }`

---

## 3. media_url 可达性实测结论（关键工程约束）

ASR 服务（阿里云）是**第三方抓取器**，它能否取到媒体取决于抖音 CDN 主机是否强制 Referer 校验。实测记录：

| 直链来源 | 主机样例 | 实测结果 |
| :--- | :--- | :--- |
| OpenCLI `video_url` | `v26-web.douyinvod.com` | ❌ `FILE_403_FORBIDDEN` |
| OpenCLI `video_url` | `v11-weba.douyinvod.com` | ✅ 成功 |
| ServiceHub `audio_addr` | `api-play.amemv.com` | ✅ 成功 |
| ServiceHub `audio_addr` | `v5-dy-ov-experiment.zjcdn.com` | ✅ 成功 |
| ServiceHub `play_addr` | `api-play.amemv.com` | ❌ 阿里云侧任务超时 |

**结论**：可达性**由具体 CDN 主机决定，不是一刀切**。因此取链与转录必须设计成带降级的链路，不能假设直链必定可用。

### 3.1 取链取值顺序

1. **OpenCLI**（首选）：`opencli douyin video {aweme_id} -f json` → `video_url`
2. **ServiceHub 解析**（可选）：`/api/video/douyin-data` → `audio_addr` 首条（pipe 分隔时取第一条）
3. **OSS 直链**（兜底）：本地下载 → ffmpeg 抽音轨 → 上传 OSS

### 3.2 OSS 兜底为什么最稳

本地下载时必须携带 `Referer: https://www.douyin.com/` 与浏览器 UA，否则抖音 CDN 返回 403。下载成功、抽音轨、上传 OSS 后，`oss_url` 是**无 Referer 约束的公网直链**，是唯一对第三方抓取器稳定可达的形态。

音轨参数（ASR 友好）：

```bash
ffmpeg -y -i input.mp4 -ac 1 -ar 16000 -b:a 32k output.mp3
```

### 3.3 可选：ServiceHub 解析直链

`/api/video/douyin-data` 以 `url_process_type: update` 调用时，会把视频写入 ServiceHub 侧索引（副作用）。**本技能仅借用其「分享链接 → 媒体直链」的解析能力**，文案全部由 `/api/asr/paid-rotation` 产出；该路线默认关闭，需显式传 `--allow-servicehub-resolve`。

---

## 4. 与 `skill-douyin-media-assistant` 的分工

| 维度 | `skill-douyin-media-assistant` | `skill-media-asr-transcriber`（本技能） |
| :--- | :--- | :--- |
| 覆盖范围 | 博主资料、视频元数据、评论、楼中楼、**文案与摘要** | **仅口播转录** |
| 文案通道 | `/api/video/douyin-text-ori` / `-arr` / `-sum` | `/api/asr/paid-rotation` |
| 是否需 ServiceHub 侧建档 | **是**（文案接口按 `aweme_ids` 查索引，未收录返回 404） | **否**（以 `media_url` 为入参） |
| 特色产出 | AI 规整稿、摘要稿 | **逐句时间戳** |
| 适用场景 | 需要「数据 + 文案」一体化、且接受建档 | 走 OpenCLI 取数链路后，只要口播文案 |

---

## 5. 错误码与排错

| 现象 | 原因 | 处理 |
| :--- | :--- | :--- |
| HTTP 500 + `FILE_403_FORBIDDEN` | ASR 抓取器取不到该 CDN 直链 | 走 OSS 兜底 |
| HTTP 500 + `阿里云ASR任务超时` | 媒体抓取或处理超时 | 走 OSS 兜底；确认 ASR 超时设置为 900s |
| `media_url_unresolved` | OpenCLI 不可用且未启用 ServiceHub 解析 | 加 `--allow-servicehub-resolve`，或检查 Chrome 与 OpenCLI 扩展 |
| `missing_credentials` | 未读到 ServiceHub 账号 | 配置 `.env` 或 `data/credentials.json` |
| `积分不足` | 账户余额耗尽 | 直接告知用户，**不自行重试刷接口** |
