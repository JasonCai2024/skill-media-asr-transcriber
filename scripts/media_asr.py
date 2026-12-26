#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
通用媒体口播转录助手 (media_asr.py)

职责边界（重要）：
  本脚本**只负责「口播转录」这一件事**。
  它不抓评论、不做博主画像、不做互动数据分析，也**不在 ServiceHub 服务器侧建立视频档案**。
  视频的元数据与互动数据由各平台采集链路负责；本脚本只解决
  「拿到一个可被外部抓取的媒体直链 → 交给 ServiceHub 付费轮转 ASR → 产出转录文案」。

输入（三类，平台无关）：
  1) **任意平台的媒体直链**（.mp4/.mp3/.m4a/.wav/.aac/.flv 等公开直链）→ 直接送 ASR，最通用
  2) **平台分享链接**（抖音等）→ 走对应平台解析器换直链后再送 ASR
  3) **平台内容页 URL / 平台内容 ID** → 同上

输出：转录文案（含可选逐句时间戳）

取链与转录链路（按可靠性降级）：
  1) 直链直用  ->  直连 ASR
  2) 平台解析器取直链（抖音走 OpenCLI） -> 直连 ASR
  3) 直链不可达 -> 本地下载(带 Referer) -> ffmpeg 抽音轨 -> OSS 上传 -> OSS 直链重连 ASR
  4) 可选 --allow-servicehub-resolve：额外允许用 ServiceHub 抖音接口解析音轨直链
"""

from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import urllib.error
import urllib.request
from pathlib import Path

try:
    from dotenv import find_dotenv, load_dotenv

    load_dotenv(find_dotenv(usecwd=True))
except ImportError:
    pass

SKILL_DIR = Path(__file__).resolve().parents[1]
DEFAULT_BASE_URL = "https://www.ccailab.top"
DEFAULT_CREDENTIALS_PATH = SKILL_DIR / "data" / "credentials.json"
# 兼容读取：复用抖音媒体助手技能已配置的同一套 ServiceHub 账号，避免重复配置
COMPAT_CREDENTIALS_PATH = (
    SKILL_DIR.parent / "skill-douyin-media-assistant" / "data" / "credentials.json"
)
BROWSER_UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/158.0.0.0 Safari/537.36"
)


# --------------------------------------------------------------------------
# 凭证
# --------------------------------------------------------------------------
def load_credentials(path: Path) -> dict:
    if not path.exists():
        return {}
    try:
        payload = json.loads(path.read_text(encoding="utf-8-sig"))
    except Exception:
        return {}
    return payload if isinstance(payload, dict) else {}


def resolve_credentials(args) -> dict:
    """读取优先级：命令行参数 > 环境变量 > 本技能 data/credentials.json > 抖音媒体助手技能的凭证文件"""
    username = first_non_empty(
        args.username,
        os.getenv("SERVICEHUB_USERNAME", ""),
        os.getenv("MEDIA_ASR_USERNAME", ""),
        os.getenv("DOUYIN_ASR_USERNAME", ""),  # 兼容旧版名称
    )
    passtoken = first_non_empty(
        args.password,
        os.getenv("SERVICEHUB_PASSTOKEN", ""),
        os.getenv("SERVICEHUB_PASSWORD", ""),
        os.getenv("MEDIA_ASR_PASSTOKEN", ""),
        os.getenv("DOUYIN_ASR_PASSTOKEN", ""),  # 兼容旧版名称
    )
    base_url = first_non_empty(args.base_url, os.getenv("SERVICEHUB_BASE_URL", ""))

    for candidate in (Path(args.credentials_file), DEFAULT_CREDENTIALS_PATH, COMPAT_CREDENTIALS_PATH):
        sh = load_credentials(candidate).get("servicehub", {})
        if not isinstance(sh, dict):
            sh = {}
        username = username or first_non_empty(str(sh.get("username", "")))
        passtoken = passtoken or first_non_empty(
            str(sh.get("passtoken", "")), str(sh.get("password", ""))
        )
        if not base_url:
            base_url = first_non_empty(str(sh.get("base_url", "")), DEFAULT_BASE_URL)
        if username and passtoken:
            break

    if not base_url:
        base_url = DEFAULT_BASE_URL

    if not base_url.startswith("http"):
        base_url = "https://" + base_url
    return {
        "base_url": base_url.rstrip("/"),
        "username": username,
        "passtoken": passtoken,
    }


def first_non_empty(*values) -> str:
    for v in values:
        if isinstance(v, str) and v.strip():
            return v.strip()
    return ""


# --------------------------------------------------------------------------
# HTTP
# --------------------------------------------------------------------------
def http_json(url: str, payload: dict, timeout: int = 180) -> dict:
    data = json.dumps(payload).encode("utf-8")
    req = urllib.request.Request(url, data=data, headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        body = exc.read().decode("utf-8", "replace")
        try:
            return {"status": "error", "http_code": exc.code, "detail": json.loads(body)}
        except Exception:
            return {"status": "error", "http_code": exc.code, "detail": body[:600]}
    except Exception as exc:
        return {"status": "error", "detail": str(exc)}


def http_multipart(url: str, data: dict, files: dict, timeout: int = 300) -> dict:
    boundary = "----MCodeBoundary7d91f2a4"
    parts = []
    for k, v in data.items():
        parts.append(
            f"--{boundary}\r\nContent-Disposition: form-data; name=\"{k}\"\r\n\r\n{v}\r\n".encode("utf-8")
        )
    for k, (filename, payload, ctype) in files.items():
        parts.append(
            (
                f"--{boundary}\r\nContent-Disposition: form-data; name=\"{k}\"; "
                f"filename=\"{filename}\"\r\nContent-Type: {ctype}\r\n\r\n"
            ).encode("utf-8")
            + payload
            + b"\r\n"
        )
    parts.append(f"--{boundary}--\r\n".encode("utf-8"))
    body = b"".join(parts)
    req = urllib.request.Request(
        url, data=body, headers={"Content-Type": f"multipart/form-data; boundary={boundary}"}
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        return {"success": False, "http_code": exc.code, "message": exc.read().decode("utf-8", "replace")[:600]}
    except Exception as exc:
        return {"success": False, "message": str(exc)}


# --------------------------------------------------------------------------
# 输入归一化
# --------------------------------------------------------------------------
def extract_aweme_id(text: str) -> str:
    """从分享口令 / 短链 / 完整 URL 中提取 aweme_id"""
    s = (text or "").strip()
    if re.fullmatch(r"\d{15,25}", s):
        return s
    for pat in (r"douyin\.com/video/(\d{15,25})", r"modal_id=(\d{15,25})", r"/share/video/(\d{15,25})"):
        m = re.search(pat, s)
        if m:
            return m.group(1)
    m = re.search(r"(\d{18,20})", s)
    return m.group(1) if m else ""


def resolve_share_url(text: str) -> str:
    """从分享口令中提取真实 URL；短链则跟随重定向展开"""
    m = re.search(r"https?://[^\s]+", text or "")
    if not m:
        return ""
    url = m.group(0).rstrip("，。！？；、）)】]\"'")
    if "v.douyin.com" not in url:
        return url
    try:
        req = urllib.request.Request(url, headers={"User-Agent": BROWSER_UA})
        with urllib.request.urlopen(req, timeout=20) as resp:
            final = resp.geturl()
            m2 = re.search(r"/share/video/(\d{15,25})", final) or re.search(r"/video/(\d{15,25})", final)
            if m2:
                return f"https://www.douyin.com/video/{m2.group(1)}"
            return final
    except Exception:
        return url


# --------------------------------------------------------------------------
# 平台识别与直链识别（平台无关）
# --------------------------------------------------------------------------
MEDIA_EXT_RE = re.compile(
    r"\.(mp4|m4v|mov|mkv|webm|flv|mp3|m4a|aac|wav|ogg|opus|wma|aiff|flac)(\?|#|$)",
    re.I,
)
# 无扩展名的 CDN 直链特征（如抖音/常见对象存储/流媒体 CDN）
# 这类 URL 不带 .mp4 后缀，但路径或查询参数里能看出是媒体文件
MEDIA_HINT_RE = re.compile(
    r"(mime_type=video|mime_type=audio|/video/tos/|/audio/|\.m3u8"
    r"|videoplayback|/vod/|/media/|/stream/|/hls/"
    r"|/aweme/v1/play/|video_id=|/play\?.*file_id=)",
    re.I,
)
# 常见视频平台域名特征 -> 平台标识
PLATFORM_PATTERNS = [
    ("douyin", re.compile(r"(douyin\.com|iesdouyin\.com|douyinvod\.com)", re.I)),
    ("bilibili", re.compile(r"(bilibili\.com|bilivideo\.com)", re.I)),
    ("xiaohongshu", re.compile(r"(xiaohongshu\.com|xhslink\.com)", re.I)),
    ("kuaishou", re.compile(r"(kuaishou\.com|chenzhongtech\.com)", re.I)),
    ("weibo", re.compile(r"(weibo\.com|weibocdn\.com)", re.I)),
    ("youtube", re.compile(r"(youtube\.com|youtu\.be|googlevideo\.com)", re.I)),
]
# 内容页路径特征：出现这些说明是"网页"而非"媒体文件"
CONTENT_PAGE_RE = re.compile(
    r"(/video/\d{15,}|/explore/|/note/|/status/|/watch\?|youtu\.be/|/user/|/share/video/)",
    re.I,
)


def looks_like_direct_media_url(url: str) -> bool:
    """判断 URL 是否已经是可直接送 ASR 的媒体文件直链。

    覆盖三种形态：
      1. 带媒体扩展名            .../a.mp4  .../b.mp3?x=1
      2. 无扩展名但含媒体特征     .../tos-cn-ve-15/xxx/?mime_type=video_mp4
      3. 流媒体清单              .../index.m3u8
    并排除明显的内容页（抖音/B站/小红书等页面 URL 含 /video/{id} 等特征）。
    """
    if not url:
        return False
    if CONTENT_PAGE_RE.search(url):
        return False
    return bool(MEDIA_EXT_RE.search(url) or MEDIA_HINT_RE.search(url))


def detect_platform(url: str) -> str:
    """从 URL 识别平台；无法识别返回 unknown"""
    for name, pattern in PLATFORM_PATTERNS:
        if pattern.search(url or ""):
            return name
    return "unknown"


# --------------------------------------------------------------------------
# 取媒体直链
# --------------------------------------------------------------------------
def find_opencli() -> str:
    for name in ("opencli", "opencli.cmd", "opencli.exe"):
        found = shutil.which(name)
        if found:
            return found
    return ""


def resolve_douyin_via_opencli(aweme_id: str, timeout: int = 180) -> dict:
    """用 OpenCLI 驱动本地 Chrome 取无水印直链（与智能体主采集通道一致，0 消耗、0 风控）"""
    exe = find_opencli()
    if not exe:
        return {"ok": False, "error": "未找到 opencli 命令"}
    try:
        cp = subprocess.run(
            [exe, "douyin", "video", aweme_id, "-f", "json"],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
        )
    except Exception as exc:
        return {"ok": False, "error": str(exc)}
    out = (cp.stdout or "").strip()
    start = out.find("{")
    if start < 0:
        return {"ok": False, "error": f"OpenCLI 无有效输出 (exit={cp.returncode})", "stderr": (cp.stderr or "")[:400]}
    try:
        data = json.loads(out[start:])
    except Exception as exc:
        return {"ok": False, "error": f"OpenCLI 输出解析失败: {exc}"}
    media_url = data.get("video_url") or ""
    if not media_url:
        return {"ok": False, "error": "OpenCLI 未返回 video_url"}
    return {
        "ok": True,
        "media_url": media_url,
        "title": data.get("title", ""),
        "duration": data.get("duration", 0),
        "author": data.get("author", ""),
    }


def resolve_via_servicehub(base_url: str, auth: dict, share_url: str) -> dict:
    """可选路线：用 ServiceHub douyin-data 解析音轨直链。注意：这是「解析直链」，不是「取文案」"""
    res = http_json(
        f"{base_url}/api/video/douyin-data",
        {
            "username": auth["username"],
            "passtoken": auth["passtoken"],
            "raw_url_inputs": share_url,
            "url_type": "videourl",
            "url_process_type": "update",
            "page_turns": 1,
        },
        timeout=300,
    )
    videos = res.get("videos") or []
    if not videos:
        return {"ok": False, "error": "ServiceHub 未返回视频记录", "raw": res}
    audio = first_non_empty(str(videos[0].get("audio_addr") or ""), str(videos[0].get("play_addr") or ""))
    if audio and "|" in audio:
        audio = audio.split("|")[0]
    if not audio:
        return {"ok": False, "error": "ServiceHub 未返回音轨直链", "raw": res}
    return {"ok": True, "media_url": audio, "title": videos[0].get("desc", "")}


# --------------------------------------------------------------------------
# OSS 兜底：本地下载 -> ffmpeg 抽音轨 -> 上传 OSS
# --------------------------------------------------------------------------
def find_ffmpeg() -> str:
    return shutil.which("ffmpeg") or r"C:\Program Files\FFmpeg\bin\ffmpeg.exe"


def find_ffprobe() -> str:
    ffprobe = shutil.which("ffprobe") or r"C:\Program Files\FFmpeg\bin\ffprobe.exe"
    return ffprobe if Path(ffprobe).exists() else ""


MAX_OSS_UPLOAD_BYTES = 900 * 1024  # ServiceHub OpenResty 代理限制 ~1MB，安全分片上限 900KB


def download_media(media_url: str, dest: Path, timeout: int = 300) -> bool:
    headers = {"User-Agent": BROWSER_UA, "Referer": "https://www.douyin.com/"}
    req = urllib.request.Request(media_url, headers=headers)
    # 优先绕过本地代理直连国内 CDN；若直连失败再回退默认 opener
    openers = [
        urllib.request.build_opener(urllib.request.ProxyHandler({})),
        urllib.request.build_opener(),
    ]
    for opener in openers:
        try:
            with opener.open(req, timeout=timeout) as resp:
                with dest.open("wb") as fh:
                    shutil.copyfileobj(resp, fh)
            if dest.exists() and dest.stat().st_size > 1024:
                return True
        except Exception:
            continue
    return False


def probe_duration_ms(path: Path) -> int:
    ffprobe = find_ffprobe()
    if not ffprobe or not path.exists():
        return 0
    cmd = [
        ffprobe, "-v", "error", "-show_entries", "format=duration",
        "-of", "default=noprint_wrappers=1:nokey=1", str(path),
    ]
    try:
        out = subprocess.check_output(cmd, stderr=subprocess.DEVNULL, timeout=30).decode().strip()
        return int(round(float(out) * 1000)) if out else 0
    except Exception:
        return 0


def split_audio_chunks(audio: Path, tmpdir: Path, max_bytes: int = MAX_OSS_UPLOAD_BYTES) -> list[Path]:
    """当音频超过 ~900KB 时按时长均匀切分 MP3 分片，避免触发 OpenResty 413"""
    if not audio.exists():
        return []
    size = audio.stat().st_size
    if size <= max_bytes:
        return [audio]

    ffmpeg = find_ffmpeg()
    if not ffmpeg or not Path(ffmpeg).exists():
        return [audio]

    dur_ms = probe_duration_ms(audio)
    if dur_ms > 0:
        # 预留 820KB 安全余量估算单片秒数
        seg_sec = max(30, min(200, int((dur_ms / 1000.0) * (820 * 1024) / size)))
    else:
        seg_sec = 180

    chunk_pattern = tmpdir / "chunk_%03d.mp3"
    cmd = [
        ffmpeg, "-y", "-i", str(audio),
        "-f", "segment", "-segment_time", str(seg_sec),
        "-reset_timestamps", "1",
        "-ac", "1", "-ar", "16000", "-b:a", "32k",
        str(chunk_pattern),
    ]
    try:
        cp = subprocess.run(cmd, capture_output=True, text=True, errors="replace", timeout=600)
        if cp.returncode == 0:
            chunks = sorted(tmpdir.glob("chunk_*.mp3"))
            if chunks:
                return chunks
    except Exception:
        pass
    return [audio]


def extract_audio(src: Path, dest: Path) -> bool:
    ffmpeg = find_ffmpeg()
    if not ffmpeg or not Path(ffmpeg).exists():
        return False
    cmd = [ffmpeg, "-y", "-i", str(src), "-ac", "1", "-ar", "16000", "-b:a", "32k", str(dest)]
    try:
        cp = subprocess.run(cmd, capture_output=True, text=True, errors="replace", timeout=600)
    except Exception:
        return False
    return cp.returncode == 0 and dest.exists() and dest.stat().st_size > 0


def upload_to_oss(base_url: str, auth: dict, file_path: Path) -> tuple[str, str]:
    res = http_multipart(
        f"{base_url}/api/oss/upload-audio",
        {
            "username": auth["username"],
            "passtoken": auth["passtoken"],
            "filename": file_path.name,
        },
        {"audio_file": (file_path.name, file_path.read_bytes(), "application/octet-stream")},
        timeout=300,
    )
    if not res.get("success"):
        err = first_non_empty(
            f"http={res.get('http_code')} {res.get('message', '')}" if res.get("http_code") else str(res.get("message", "")),
            "OSS 上传返回失败",
        )
        return "", err[:300]
    oss_url = first_non_empty(str((res.get("data") or {}).get("oss_url") or ""))
    return oss_url, ("" if oss_url else "OSS 返回空 URL")


def delete_from_oss(base_url: str, auth: dict, oss_url: str) -> bool:
    try:
        res = http_json(
            f"{base_url}/api/oss/delete-audio",
            {
                "username": auth["username"],
                "passtoken": auth["passtoken"],
                "oss_url": oss_url,
            },
            timeout=60,
        )
        return bool(res.get("success"))
    except Exception:
        return False


# --------------------------------------------------------------------------
# ASR
# --------------------------------------------------------------------------
def call_paid_rotation(
    base_url: str,
    auth: dict,
    media_url: str,
    transcript_format: str,
    provider: str,
    model: str,
    deduct: bool,
    timeout: int = 900,
) -> dict:
    return http_json(
        f"{base_url}/api/asr/paid-rotation",
        {
            "username": auth["username"],
            "passtoken": auth["passtoken"],
            "provider": provider,
            "model": model,
            "media_url": media_url,
            "deduct_points": deduct,
            "transcript_format": transcript_format,
        },
        timeout=timeout,
    )


def asr_failed(res: dict) -> bool:
    """判定 ASR 是否失败（接口报错 / 无转录文本）"""
    if not isinstance(res, dict):
        return True
    if res.get("status") == "error":
        return True
    data = res.get("data") or {}
    if not data.get("transcribed_text"):
        return True
    if res.get("code") not in (200, "200", None):
        return True
    return False


def asr_error_text(res: dict) -> str:
    if not isinstance(res, dict):
        return "无响应"
    detail = res.get("detail")
    if isinstance(detail, dict):
        return str(detail.get("detail") or detail)
    if detail:
        return str(detail)[:400]
    return str(res.get("message") or res)[:400]


# --------------------------------------------------------------------------
# Markdown 输出
# --------------------------------------------------------------------------
def ms_to_clock(ms) -> str:
    try:
        total = int(ms or 0) / 1000
    except (TypeError, ValueError):
        return "00:00"
    h, m, s = int(total // 3600), int((total % 3600) // 60), int(total % 60)
    return f"{h}:{m:02d}:{s:02d}" if h > 0 else f"{m:02d}:{s:02d}"


def build_markdown(payload: dict) -> str:
    segs = payload.get("transcript_segments") or []
    lines = [
        "## 🎙️ 口播转录文案",
        "",
        "> [!NOTE] 转录来源",
        f"> ServiceHub 付费轮转 ASR（`/api/asr/paid-rotation`），取链方式：{payload.get('media_source', '-')}",
        "",
        "### 规整全文",
        "",
        payload.get("transcribed_text", ""),
        "",
    ]
    if segs:
        lines += ["### 逐句时间轴 (ASR 句级时间戳)", ""]
        for s in segs:
            lines.append(
                f"- `[{ms_to_clock(s.get('begin_time'))} → {ms_to_clock(s.get('end_time'))}]` {s.get('text', '')}".rstrip()
            )
        lines.append("")
    return "\n".join(lines)


# --------------------------------------------------------------------------
# 主流程
# --------------------------------------------------------------------------
def transcribe(args) -> dict:
    auth = resolve_credentials(args)
    if not auth["username"] or not auth["passtoken"]:
        return {
            "success": False,
            "error": "missing_credentials",
            "message": "缺少 ServiceHub 凭证：请通过 --username/--password、环境变量或 data/credentials.json 提供。",
        }

    raw_input = args.input
    share_url = resolve_share_url(raw_input)
    platform = detect_platform(share_url)
    # 分享口令与短链本身不含 aweme_id，必须先展开短链再取 ID
    aweme_id = extract_aweme_id(raw_input) or extract_aweme_id(share_url)

    media_url = ""
    media_source = ""
    title = ""
    attempts = []

    # ---- 步骤 1：取媒体直链 ----
    # 1-A 已经是媒体文件直链 -> 直接使用（平台无关，最通用）
    if looks_like_direct_media_url(share_url):
        media_url, media_source = share_url, "direct-url"
        attempts.append({"step": "direct-url", "ok": True, "platform": platform})

    # 1-B 平台分享链接 -> 走该平台的解析器
    if not media_url and platform == "douyin" and aweme_id:
        r = resolve_douyin_via_opencli(aweme_id)
        if r.get("ok"):
            media_url, media_source = r["media_url"], "opencli"
            title = r.get("title", "")
            attempts.append({"step": "opencli", "ok": True})
        else:
            attempts.append({"step": "opencli", "ok": False, "error": r.get("error")})

    # 1-C 抖音兜底：ServiceHub 抖音接口解析音轨直链（可选，需显式开启）
    if not media_url and args.allow_servicehub_resolve and share_url and platform == "douyin":
        r = resolve_via_servicehub(auth["base_url"], auth, share_url)
        if r.get("ok"):
            media_url, media_source = r["media_url"], "servicehub-resolve"
            title = r.get("title", "")
            attempts.append({"step": "servicehub-resolve", "ok": True})
        else:
            attempts.append({"step": "servicehub-resolve", "ok": False, "error": r.get("error")})

    if not media_url:
        hint = (
            "该平台尚未实现专用解析器，请改传媒体文件直链（.mp4/.mp3/.m4a 等）"
            if platform not in ("douyin", "unknown")
            else "可加 --allow-servicehub-resolve 启用 ServiceHub 抖音解析路线"
        )
        return {
            "success": False,
            "error": "media_url_unresolved",
            "message": f"未能解析出可用的媒体直链（识别平台：{platform}）。{hint}",
            "platform": platform,
            "attempts": attempts,
        }

    # ---- 步骤 2：直连 ASR ----
    res = call_paid_rotation(
        auth["base_url"], auth, media_url, args.format, args.provider, args.model, not args.no_deduct
    )
    attempts.append(
        {
            "step": "asr-direct",
            "ok": not asr_failed(res),
            "error": asr_error_text(res) if asr_failed(res) else "",
        }
    )

    oss_url = ""
    if asr_failed(res):
        # ---- 步骤 3：OSS 分片兜底（本地下载 -> ffmpeg 抽音轨 -> <=900KB 分片 -> OSS -> 重试与时间轴合并）----
        res, fallback_source, oss_attempts = run_oss_fallback_asr(
            auth, media_url, args.format, args.provider, args.model, not args.no_deduct
        )
        attempts.extend(oss_attempts)
        if not asr_failed(res) and fallback_source:
            media_source = fallback_source

    if asr_failed(res):
        return {
            "success": False,
            "error": "asr_failed",
            "message": asr_error_text(res),
            "media_source": media_source,
            "attempts": attempts,
        }

    data = res.get("data") or {}
    payload = {
        "success": True,
        "platform": platform,
        "aweme_id": aweme_id,
        "title": title,
        "media_source": media_source,
        "media_url": media_url,
        "task_id": data.get("task_id"),
        "audio_duration_seconds": data.get("audio_duration_seconds"),
        "processing_time": data.get("processing_time"),
        "transcript_format": data.get("transcript_format"),
        "transcribed_text": data.get("transcribed_text", ""),
        "transcript_segments": data.get("transcript_segments") or [],
        "attempts": attempts,
    }

    if args.output_md:
        out = Path(args.output_md)
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(build_markdown(payload), encoding="utf-8")
        payload["markdown_path"] = str(out.resolve())

    if attempts and any(a.get("oss_cleaned") for a in attempts):
        payload["oss_cleaned"] = True

    return payload


def run_oss_fallback_asr(
    auth: dict,
    media_url: str,
    fmt: str,
    provider: str,
    model: str,
    deduct: bool,
) -> tuple[dict, str, list[dict]]:
    """本地下载媒体 -> ffmpeg 抽音轨 -> 超限(>900KB)自动分片上传 OSS -> 逐片 ASR 并按时间偏移合并"""
    logs: list[dict] = []
    tmpdir = Path(tempfile.mkdtemp(prefix="media_asr_"))
    try:
        media = tmpdir / "media.mp4"
        if not download_media(media_url, media):
            logs.append({"step": "oss-fallback", "ok": False, "error": "媒体下载失败（可能直链需 Referer 且已失效）"})
            return {"status": "error", "message": "媒体下载失败"}, "", logs

        audio = tmpdir / "audio.mp3"
        if not extract_audio(media, audio):
            audio = media

        chunks = split_audio_chunks(audio, tmpdir)
        if not chunks:
            logs.append({"step": "oss-fallback", "ok": False, "error": "音频分片结果为空"})
            return {"status": "error", "message": "音频分片失败"}, "", logs

        merged_texts: list[str] = []
        merged_segments: list[dict] = []
        last_task_id = None
        total_proc_time = 0.0
        offset_ms = 0

        for idx, chunk in enumerate(chunks):
            chunk_dur_ms = probe_duration_ms(chunk)
            oss_url, up_err = upload_to_oss(auth["base_url"], auth, chunk)
            if not oss_url:
                logs.append({
                    "step": "oss-fallback",
                    "chunk": f"{idx + 1}/{len(chunks)}",
                    "bytes": chunk.stat().st_size,
                    "ok": False,
                    "error": f"OSS 上传失败: {up_err}",
                })
                return {"status": "error", "message": f"OSS 上传失败: {up_err}"}, "", logs

            try:
                res = call_paid_rotation(auth["base_url"], auth, oss_url, fmt, provider, model, deduct)
                failed = asr_failed(res)
                cleaned = delete_from_oss(auth["base_url"], auth, oss_url)
                logs.append({
                    "step": "asr-via-oss",
                    "chunk": f"{idx + 1}/{len(chunks)}",
                    "bytes": chunk.stat().st_size,
                    "offset_ms": offset_ms,
                    "ok": not failed,
                    "oss_cleaned": cleaned,
                    "error": asr_error_text(res) if failed else "",
                })
                if failed:
                    return res, "", logs
            except Exception as exc:
                delete_from_oss(auth["base_url"], auth, oss_url)
                raise exc

            data = res.get("data") or {}
            last_task_id = data.get("task_id") or last_task_id
            try:
                total_proc_time += float(data.get("processing_time") or 0)
            except Exception:
                pass

            txt = (data.get("transcribed_text") or "").strip()
            if txt:
                merged_texts.append(txt)

            segs = data.get("transcript_segments") or []
            for seg in segs:
                if isinstance(seg, dict):
                    s_copy = dict(seg)
                    try:
                        s_copy["begin_time"] = int(s_copy.get("begin_time", 0)) + offset_ms
                        s_copy["end_time"] = int(s_copy.get("end_time", 0)) + offset_ms
                    except Exception:
                        pass
                    merged_segments.append(s_copy)

            if chunk_dur_ms <= 0:
                try:
                    chunk_dur_ms = int(round(float(data.get("audio_duration_seconds") or 0) * 1000))
                except Exception:
                    chunk_dur_ms = 0
            offset_ms += chunk_dur_ms

        source_tag = "oss-chunked-upload" if len(chunks) > 1 else "oss-upload"
        merged_res = {
            "success": True,
            "data": {
                "task_id": last_task_id,
                "audio_duration_seconds": round(offset_ms / 1000.0, 2),
                "processing_time": round(total_proc_time, 2),
                "transcript_format": fmt,
                "transcribed_text": "\n".join(merged_texts) if len(merged_texts) > 1 else (merged_texts[0] if merged_texts else ""),
                "transcript_segments": merged_segments,
            },
        }
        return merged_res, source_tag, logs
    finally:
        shutil.rmtree(tmpdir, ignore_errors=True)


# --------------------------------------------------------------------------
def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        description="通用媒体口播转录助手（ServiceHub 付费轮转 ASR）"
    )
    p.add_argument(
        "input",
        help="媒体文件直链（.mp4/.mp3/.m4a 等，平台无关）或平台分享链接（当前已实现抖音解析）",
    )
    p.add_argument("--username", default="", help="ServiceHub 用户名")
    p.add_argument("--password", default="", help="ServiceHub 密码或 passtoken")
    p.add_argument("--base-url", default="", help="ServiceHub 服务地址，默认 https://www.ccailab.top")
    p.add_argument("--credentials-file", default=str(DEFAULT_CREDENTIALS_PATH), help="本地凭证文件路径")
    p.add_argument(
        "--format",
        choices=["plain_text", "sentence_timestamps", "word_timestamps"],
        default="sentence_timestamps",
        help="返回格式，默认 sentence_timestamps（逐句时间戳）",
    )
    p.add_argument("--provider", default="aliyun", help="ASR 服务商，默认 aliyun")
    p.add_argument("--model", default="paraformer-v2", help="ASR 模型，默认 paraformer-v2")
    p.add_argument("--no-deduct", action="store_true", help="不扣除积分（默认扣除）")
    p.add_argument("--output-md", default="", help="额外输出 Markdown 文本到指定路径")
    p.add_argument(
        "--allow-servicehub-resolve",
        action="store_true",
        help="抖音链接解析失败时，允许额外用 ServiceHub douyin-data 解析音轨直链",
    )
    return p


def main() -> int:
    args = build_parser().parse_args()
    try:
        result = transcribe(args)
    except Exception as exc:
        result = {"success": False, "error": "unexpected_error", "message": str(exc)}
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0 if result.get("success") else 1


if __name__ == "__main__":
    sys.exit(main())
