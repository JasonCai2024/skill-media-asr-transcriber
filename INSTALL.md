# 安装与探活手册 · skill-media-asr-transcriber

## 〇、平台支持现状

| 输入 | 是否需要额外依赖 | 说明 |
| :--- | :--- | :--- |
| **媒体文件直链**（`.mp4/.mp3/.m4a/.wav/...`） | **不需要** opencli | 平台无关，最通用路径 |
| 抖音分享链接 / 视频页 / `aweme_id` | 需要 `opencli` + Chrome | 内置第一种平台解析器 |
| B 站 / 小红书 / 视频号等页面链接 | — | **暂未内置解析器**，会提示改传媒体直链 |

## 一、环境依赖

| 依赖 | 版本 | 检查命令 | 缺失后果 |
| :--- | :--- | :--- | :--- |
| Python | ≥ 3.9 | `python --version` | 致命，无法运行 |
| ffmpeg | ≥ 6.0 | `ffmpeg -version` | OSS 兜底时直接上传原始媒体（仍可用） |
| opencli | ≥ 1.8 | `opencli --version` | **仅抖音链接受影响**，可加 `--allow-servicehub-resolve` 降级 |
| Chrome + OpenCLI 扩展 | 任意 | `opencli doctor` | 同 opencli |

## 二、安装

```bash
git clone https://github.com/JasonCai2024/skill-media-asr-transcriber.git
cd skill-media-asr-transcriber
```

## 三、凭证配置（三选一，优先级从高到低）

### 方式 1 · 环境变量（推荐用于 CI / 自动化）

```bash
export SERVICEHUB_USERNAME="<你的账号>"
export SERVICEHUB_PASSTOKEN="<你的 passtoken>"
```

Windows PowerShell：

```powershell
$env:SERVICEHUB_USERNAME = "<你的账号>"
$env:SERVICEHUB_PASSTOKEN = "<你的 passtoken>"
```

### 方式 2 · `.env` 文件

```bash
cp .env.example .env
# 编辑 .env 填入真实值
```

### 方式 3 · 本地凭证文件

```bash
mkdir -p data
# 按 .env.example 的结构写入 data/credentials.json
```

> **兼容说明**：若 `../skill-douyin-media-assistant/data/credentials.json` 已存在 ServiceHub 账号，本技能会自动读取，无需重复配置。

## 四、健康探活

```bash
# 1) OpenCLI 与 Chrome 会话
opencli doctor
#    期望输出包含 [OK] Daemon / [OK] Extension / [OK] Connectivity

# 2) ffmpeg
ffmpeg -version

# 3) 冒烟测试：转录一条短视频
python scripts/media_asr.py "https://www.douyin.com/video/7710153312460492075"
#    期望 JSON 中 success=true 且 transcribed_text 非空
```

## 五、常见问题

| 现象 | 处理 |
| :--- | :--- |
| `未找到 opencli 命令` | 安装：`npm install -g @jackwener/opencli`，并确认 Chrome 已装 OpenCLI 扩展且已连接 |
| `media_url_unresolved` | 加 `--allow-servicehub-resolve`；或检查 Chrome 是否开着、扩展是否连接 |
| `FILE_403_FORBIDDEN` | 脚本会自动走 OSS 兜底；若仍失败，检查 ffmpeg 与 OSS 上传权限 |
| `阿里云ASR任务超时` | 确认调用超时为 900s；长视频请单独处理，不要批量合并 |
| `积分不足` | 前往 https://www.ccailab.top 充值，脚本不会自动重试 |

## 六、卸载

```bash
rm -rf skill-media-asr-transcriber
```
