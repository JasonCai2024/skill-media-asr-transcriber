# skill-media-asr-transcriber · 通用媒体口播转录助手

> **公开仓库**：https://github.com/JasonCai2024/skill-media-asr-transcriber
>
> ```bash
> git clone https://github.com/JasonCai2024/skill-media-asr-transcriber.git
> ```

## 一、项目简介与技能定位

把一个**媒体文件直链**或**平台内容分享链接**变成一份**口播转录文案**（可选带**逐句时间戳**）——不需要在 ServiceHub 服务器侧建立视频档案。

### 三大关键卖点

1. **平台无关**：ASR 层只吃 `media_url`，不关心来源平台。任意公开媒体直链（自有 CDN、OSS、对象存储、B 站/小红书/视频号导出的直链等）都能转录；抖音只是内置的第一种平台解析器，可继续扩展。
2. **不依赖视频索引**：走 ServiceHub 付费轮转 ASR（`/api/asr/paid-rotation`），以媒体直链为入参，新发布视频不必先建档即可转录，避免「视频信息不存在」404。
3. **逐句时间戳开箱即用**：每句带 `begin_time` / `end_time`，直接用于定位开场 Hook、金句与 CTA 的秒级位置，天然对接短视频拆解与字幕对齐场景。
4. **三段兜底取链**：媒体直链直用 → 平台解析器（抖音走 OpenCLI，0 消耗、0 风控）→ 本地下载转 OSS 直链，逐级降级，单点失败不阻断整条流程。

## 二、业务流程

```mermaid
flowchart TD
    In["媒体直链 / 平台分享链接"] --> J{"输入类型判定"}
    J -->|"媒体文件直链"| D["直接使用（平台无关）"]
    J -->|"抖音分享链接/ID"| O1["opencli douyin video → video_url"]
    J -->|"其他平台页面"| U["提示：请改传媒体直链"]
    O1 -->|失败且允许| O2["ServiceHub douyin-data → audio_addr"]
    D --> A["ASR /api/asr/paid-rotation"]
    O1 --> A
    O2 --> A
    A -->|200 + 有文本| R["转录文案 + 逐句时间戳"]
    A -->|403 / 超时| F["本地下载(Referer) → ffmpeg 抽音轨 → OSS 上传"]
    F --> A2["以 OSS 直链重试 ASR"]
    A2 -->|成功| R
    A2 -->|失败| ERR["返回 attempts 链路日志"]
    R --> C["清理 OSS 临时文件"]
```

## 三、获取与安装配置

### 环境依赖

| 依赖 | 版本要求 | 用途 | 缺失影响 |
| :--- | :--- | :--- | :--- |
| Python | ≥ 3.9 | 运行转录脚本 | 致命 |
| `ffmpeg` | ≥ 6.0 | OSS 兜底时抽音轨 | 可降级（直接上传原始媒体） |
| `opencli` + Chrome | ≥ 1.8 | **仅抖音链接**需要；直链输入不需要 | 抖音链接可改走 `--allow-servicehub-resolve` |

### 一键健康探活

```bash
# 检查 ServiceHub 凭证是否读到
python scripts/media_asr.py --help
# 检查 ffmpeg
ffmpeg -version
# 仅抖音场景需要
opencli doctor
```

### 安装

```bash
git clone https://github.com/JasonCai2024/skill-media-asr-transcriber.git
cd skill-media-asr-transcriber
cp .env.example .env
# 编辑 .env 填入 ServiceHub 账号
```

## 四、使用说明

### 能做什么 · 怎么对 AI 助理说

| 能力名称 | 自然语言提示词触发话术 | 底层 CLI 执行命令 |
| :--- | :--- | :--- |
| 媒体直链转录（最通用） | 「把这段音频转录成文字：`<直链>`」 | `python scripts/media_asr.py "<直链>"` |
| 口播转录（含时间戳） | 「把这个抖音视频的口播转录出来：`<链接>`」 | `python scripts/media_asr.py "<链接>"` |
| 只要纯文本 | 「提取这条视频的逐字稿，不要时间戳：`<链接>`」 | `python scripts/media_asr.py "<链接>" --format plain_text` |
| 逐句时间轴 | 「我要这个视频每一句的时间点，方便定位开场 Hook：`<链接>`」 | `python scripts/media_asr.py "<链接>" --format sentence_timestamps` |
| 导出 Markdown | 「转录出来并存成 Markdown：`<链接>`」 | `python scripts/media_asr.py "<链接>" --output-md "./out/transcript.md"` |
| 启用 ServiceHub 取链 | 「OpenCLI 用不了，帮我换个方式取这条视频的文案：`<链接>`」 | `python scripts/media_asr.py "<链接>" --allow-servicehub-resolve` |

### 典型实战场景工作流

**场景 1 · 任意音频素材转录（平台无关）**

```bash
# 自有 CDN / OSS / 采访录音 均可直接送
python scripts/media_asr.py "https://your-cdn.com/podcast/ep12.mp3" --output-md "./out/ep12.md"
```

**场景 2 · 标杆视频开场 Hook 拆解**

```bash
# 1) 转录并拿到逐句时间戳
python scripts/media_asr.py "<抖音视频分享链接>" --output-md "./out/hook.md"
# 2) 打开 out/hook.md，定位前 3~5 秒对应的语句与时间区间
#    → 形成「钩子出现在 00:00 → 00:07，第 2 层信息在 00:07 抛出」的秒级结论
```

**场景 3 · 批量素材转录**

```bash
# 逐条循环（单次只处理一个，避免长音频合并请求超时）
while read -r url; do
  python scripts/media_asr.py "$url" --output-md "./out/$(echo "$url" | md5sum | cut -c1-8).md"
done < urls.txt
```

## 五、凭证安全与隔离规范

1. **绝不硬编码**：ServiceHub 用户名与 passtoken 只从命令行参数、环境变量或 `.env` / `data/credentials.json` 读取。
2. **物理隔离**：`.env` 与 `data/credentials.json` 均已在 `.gitignore` 中忽略，仓库内不会出现真实凭证。
3. **不落盘业务数据**：媒体下载与音轨抽取使用系统临时目录，流程结束即删除；OSS 临时音频在 ASR 成功后立即调用 `/api/oss/delete-audio` 清理。
4. **本技能不上传任何本地业务文件**：只把媒体的公开直链交给 ASR 服务，不涉及用户本地资料。

## 六、文件目录结构与核心设计决策

```text
skill-media-asr-transcriber/
├─ SKILL.md                    # 技能说明书（工作说明书，非宣传页）
├─ README.md                   # 本文件
├─ INSTALL.md                  # 安装与探活手册
├─ CHANGELOG.md                # 版本变更记录
├─ .env.example                # 凭证模板（无真实值）
├─ .gitignore
├─ scripts/
│  └─ media_asr.py             # 确定性执行：输入判定 → 取链 → ASR → OSS 兜底 → 校验
└─ references/
   └─ api_spec.md              # 接口细节与实测约束（media_url 可达性等）
```

### 核心设计决策

| 决策 | 选择 | 理由 |
| :--- | :--- | :--- |
| ASR 通道 | ServiceHub `/api/asr/paid-rotation` | 以 `media_url` 为入参，不依赖视频索引，且支持逐句时间戳 |
| 输入判定 | 先判媒体直链，再判平台链接 | 媒体直链是跨平台通用路径，不应被任何平台解析器阻塞 |
| 平台解析 | 插件式分派（`PLATFORM_PATTERNS`） | 新增平台只加一个解析函数，ASR 层与兜底层零改动 |
| 抖音取链 | OpenCLI 驱动本地 Chrome | 与上层智能体数据通道一致，0 API 消耗、0 风控 |
| 兜底取链 | 本地下载 → ffmpeg → OSS → OSS 直链 | OSS 直链无 Referer 约束，是对第三方抓取器最稳的形态 |
| 批量策略 | 一次一条 | 长音频 ASR 耗时随时长增长，合并请求易超时 |
| 输出形态 | JSON 为主，Markdown 可选 | 便于上游程序消费，也便于人工阅读 |
