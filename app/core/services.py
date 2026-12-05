"""Web 服务使用的纯 Python 格式化与能力查询。"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from .commands import SAMPLE_SECONDS_OPTIONS, is_text_subtitle
from .ffmpeg import FFmpegEnv, MediaInfo, find_cover, find_subtitles
from .presets import (
    AUDIO_CODEC_OPTIONS,
    HW_AV1,
    HW_H264,
    HW_H265,
    codec_available,
    codec_labels,
    resolve_codec,
    ten_bit_note,
)
from .task import Task
from .utils import (
    AUDIO_EXTS,
    COVER_EXTS,
    SUB_EXTS,
    VIDEO_EXTS,
    human_duration,
    human_size,
    media_root_dir,
    resolve_safe_path,
)

# --------------------------------------------------------------------------- #
# 压缩页：用途一键配置 & 音轨兼容警告
# --------------------------------------------------------------------------- #

USE_CASES: list[dict[str, str]] = [
    {
        "key": "share",
        "label": "要发给别人 / 放网页",
        "codec": "libx264",
        "container": "mp4",
        "pix_fmt": "",
        "audio": "aac",
        "note": (
            "H.264 8bit + MP4 + AAC：手机、电视、电脑、浏览器全都能播。"
            "上传到抖音/B站/淘宝时平台会自己转码成 H.264，所以用 H.264 + 高码率"
            "反而留出最大画质余量。浏览器也只认 H.264（对 H.265 只硬解不软解，"
            "老设备和 Linux 桌面会黑屏），放网页同样用这个。"
        ),
    },
    {
        "key": "local",
        "label": "只在自己电脑看",
        "codec": "libsvtav1",
        "container": "mp4",
        "pix_fmt": "",
        "audio": "aac",
        "note": (
            "AV1 + MP4 + AAC：本地播放器（mpv / PotPlayer / VLC）都能软解，"
            "不用管兼容性，直接拿最高的压缩率——同画质下比 H.264 省一半左右"
            "（实测四段素材 47~64%），比 H.265 再省三成半。"
            "1080p 下编码速度还比 H.265 快得多。"
            "代价：拷给别人或传到手机可能播不了。"
        ),
    },
]

_POOR_MP4_AUDIO = {
    "ac3": "AC3",
    "eac3": "EAC3",
    "dts": "DTS",
    "truehd": "TrueHD",
    "mlp": "MLP",
    "flac": "FLAC",
    "vorbis": "Vorbis",
    "opus": "Opus",
    "pcm_s16le": "未压缩 PCM",
    "pcm_s24le": "未压缩 PCM",
    "wmav2": "WMA",
}
_STRICT_AUDIO_CONTAINERS = {"mp4", "mov"}


def audio_compat_warning(container: str, audio_mode: str, info: MediaInfo | None) -> str:
    """「保留原始音轨」进 MP4/MOV 时，源音频可能放不出声 → 返回警告文本。"""
    if audio_mode != "copy" or container not in _STRICT_AUDIO_CONTAINERS:
        return ""
    if info is None or not getattr(info, "audios", None):
        return ""
    bad = [
        (a.codec_name, _POOR_MP4_AUDIO.get(a.codec_name, a.codec_name))
        for a in info.audios
        if a.codec_name in _POOR_MP4_AUDIO
    ]
    if not bad:
        return ""
    names = "、".join(sorted({label for _, label in bad}))
    return (
        f"⚠ 源音轨是 {names}，原样放进 {container.upper()} 后网页和很多播放器"
        "会「只有画面没有声音」。改成「重编码为 AAC」就正常了。"
    )


def _crf_supported(real_codec: str) -> bool:
    """该编码器是否支持「恒定质量 CRF」这一码率控制模式。

    VAAPI / QSV 没有 CRF：VAAPI 只有 `-rc_mode CQP`（固定 QP），QSV 只有
    `-global_quality`（固定 QP 语义）。界面若还让用户选 CRF，实际跑的是 QP，
    承诺和结果对不上 —— 体积预估也会按 CRF 模型算，偏差很大。
    """
    if not real_codec or real_codec in ("copy", "none"):
        return True
    return not (real_codec.endswith("_vaapi") or real_codec.endswith("_qsv"))


def _crf_unsupported_reason(real_codec: str) -> str:
    if _crf_supported(real_codec):
        return ""
    if real_codec.endswith("_vaapi"):
        return "VAAPI 硬件编码没有 CRF，只有固定 QP；请改用「指定视频码率」"
    return "Quick Sync 硬件编码没有 CRF，只有固定 QP；请改用「指定视频码率」"


def codec_capabilities(env: FFmpegEnv | None) -> dict[str, Any]:
    """返回编码器能力矩阵，供 Web 前端渲染编码器下拉与门控提示。"""
    items = []
    for key, label in codec_labels(env):
        ok, reason = codec_available(key, env)
        real = resolve_codec(key, env) if key not in ("copy", "none") else key
        ten_bit_ok = True
        ten_bit_why = ""
        if env and env.ready and key not in ("copy", "none"):
            if key in (HW_H264, HW_H265, HW_AV1) and not ok:
                ten_bit_ok = False
                ten_bit_why = reason
            else:
                ten_bit_ok = env.encoder_usable_10bit(real)
                ten_bit_why = "" if ten_bit_ok else (env.ten_bit_reason(real) or "该编码器不支持 10 位色深")
        items.append({
            "key": key,
            "label": label,
            "real_codec": real,
            "available": ok,
            "reason": reason,
            "ten_bit_supported": ten_bit_ok,
            "ten_bit_reason": ten_bit_why,
            "ten_bit_note": ten_bit_note(real) if key not in ("copy", "none") else "",
            "speed_supported": (key not in ("copy", "none")) and (not real.endswith("_qsv")) and (not real.endswith("_vaapi")),
            "tune_supported": real in ("libx264", "libx265"),
            # 恒定质量（CRF）门控：VAAPI / QSV 没有 CRF 这个码率控制模式，
            # 它们只有固定 QP（-rc_mode CQP / -global_quality）。界面若还让用户
            # 选「CRF」，实际跑的是 QP，承诺和结果对不上（体积预估也会偏）。
            "crf_supported": _crf_supported(real),
            "crf_reason": _crf_unsupported_reason(real),
        })

    audio_opts = [{"key": k, "label": lbl} for k, lbl in AUDIO_CODEC_OPTIONS]
    if env is not None and env.ready and env.encoder_available("libfdk_aac"):
        audio_opts.insert(2, {"key": "libfdk_aac", "label": "AAC-FDK（低码率音质更优）"})

    return {
        "codecs": items,
        "audio_codecs": audio_opts,
        "sample_seconds_options": SAMPLE_SECONDS_OPTIONS,
    }


# --------------------------------------------------------------------------- #
# 媒体信息格式化与纯文本导出
# --------------------------------------------------------------------------- #

CODEC_DISPLAY = {
    "h264": "AVC",
    "hevc": "HEVC",
    "av1": "AV1",
    "vp9": "VP9",
    "subrip": "SRT",
    "ass": "ASS",
    "mov_text": "MP4 字幕",
}


def _codec_display(codec_name: str) -> str:
    name = (codec_name or "").lower()
    return CODEC_DISPLAY.get(name, (codec_name or "").upper())


def _fmt_bitrate(bps: int) -> str:
    if not bps:
        return ""
    if bps >= 1_000_000:
        return f"{bps / 1_000_000:.2f} Mbps"
    return f"{bps / 1000:.0f} kb/s"


def _fmt_size_iec(num: int) -> str:
    if not num or num <= 0:
        return ""
    units = ["B", "KiB", "MiB", "GiB", "TiB"]
    val = float(num)
    idx = 0
    while val >= 1024 and idx < len(units) - 1:
        val /= 1024.0
        idx += 1
    if idx == 0:
        return f"{int(val)} B"
    if val >= 100:
        return f"{val:.0f} {units[idx]}"
    if val >= 10:
        return f"{val:.1f} {units[idx]}"
    return f"{val:.2f} {units[idx]}"


def _fmt_duration_ms(seconds: float) -> str:
    if not seconds or seconds <= 0:
        return ""
    total_ms = int(round(seconds * 1000))
    h, rem = divmod(total_ms, 3_600_000)
    m, rem = divmod(rem, 60_000)
    s, ms = divmod(rem, 1000)
    parts: list[str] = []
    if h:
        parts.append(f"{h} h")
    if m:
        parts.append(f"{m} min")
    if s or (not h and not m):
        parts.append(f"{s} s")
    if ms:
        parts.append(f"{ms:03d} ms")
    return " ".join(parts)


def _display_width(text: str) -> int:
    return sum(2 if ord(ch) > 0x2E80 else 1 for ch in text)


def _pad_label(text: str, width: int = 10) -> str:
    return text + " " * max(0, width - _display_width(text))


def build_info_text(info: MediaInfo) -> str:
    """把媒体信息拼成可复制的等宽对齐纯文本。"""
    def row(caption: str, value: str) -> str:
        return (_pad_label(caption, 10) + value).rstrip()

    lines: list[str] = [row("文件名", info.path.name)]
    fmt = info.format_name.upper()
    if info.format_long_name:
        fmt += f" ({info.format_long_name})"
    lines.append(row("容器", fmt))
    if info.bit_rate:
        lines.append(row("总码率", _fmt_bitrate(info.bit_rate)))
    if info.size:
        lines.append(row("大小", _fmt_size_iec(info.size)))
    if info.duration:
        lines.append(row("时长", _fmt_duration_ms(info.duration)))
    lines.append("")

    v = info.video
    if v:
        prof = " ".join(x for x in (v.profile, v.level_text) if x)
        head = f"视频(1)   {_codec_display(v.codec_name)}"
        if prof:
            head += f" · {prof}"
        lines.append(head)
        detail = [v.resolution]
        if v.aspect_ratio_text:
            detail.append(f"画面比例 {v.aspect_ratio_text}")
        if v.sample_aspect_ratio:
            detail.append(f"像素宽高比 {v.sample_aspect_ratio}")
        lines.append("          " + " · ".join(detail))
        if v.fps:
            rate = f"{v.fps:g} FPS"
            if v.fps_mode_text:
                rate += f"（{v.fps_mode_text}）"
            if v.field_order_text:
                rate += f" · {v.field_order_text}"
            lines.append(f"          {rate}")
        color = [
            x
            for x in (v.color_space_text, v.chroma_text, v.bit_depth_text, v.color_range_text)
            if x
        ]
        if color:
            lines.append("          " + " · ".join(color))
        bits = []
        if v.bit_rate:
            bits.append(_fmt_bitrate(v.bit_rate))
        size_b = info.stream_bytes(v)
        if size_b:
            bits.append(f"{_fmt_size_iec(size_b)}（占 {info.stream_share(v):.0%}）")
        if v.nb_frames:
            bits.append(f"{v.nb_frames:,} 帧")
        if bits:
            lines.append("          " + " · ".join(bits))
        if v.creation_text:
            lines.append(f"          编码时间 {v.creation_text}")
        lines.append("")

    indent = " " * 10
    for i, a in enumerate(info.audios):
        head = f"音频({len(info.audios)})" if i == 0 else ""
        first = f"#{a.index}  {_codec_display(a.codec_name)}"
        if a.profile:
            first += f" · {a.profile}"
        if a.channel_text:
            first += f" · {a.channel_text}（{a.channels}ch）"
        if a.sample_rate:
            first += f" · {a.sample_rate / 1000:g} kHz"
        if a.bit_rate:
            first += f" · {_fmt_bitrate(a.bit_rate)}"
        lines.append(_pad_label(head) + first)
        extra = []
        if a.bit_depth_text:
            extra.append(a.bit_depth_text)
        size_b = info.stream_bytes(a)
        if size_b:
            extra.append(f"{_fmt_size_iec(size_b)}（占 {info.stream_share(a):.0%}）")
        if a.language:
            extra.append(f"[{a.language}]")
        if extra:
            lines.append(indent + " · ".join(extra))
    if info.audios:
        lines.append("")

    for i, s in enumerate(info.subtitles):
        head = f"字幕({len(info.subtitles)})" if i == 0 else ""
        s_row = f"#{s.index}  {_codec_display(s.codec_name)}"
        if s.language:
            s_row += f"  [{s.language}]"
        if s.is_default:
            s_row += "  默认"
        lines.append(_pad_label(head) + s_row)

    return "\n".join(lines).strip()


def format_media_info_payload(info: MediaInfo) -> dict[str, Any]:
    """把 MediaInfo 转成前端渲染所需的完整结构化 JSON。"""
    sidecar_subs = [str(p) for p in find_subtitles(info.path)] if info.path.exists() else []
    sidecar_cover = find_cover(info.path) if info.path.exists() else None

    v_dict = None
    color_rows: list[dict[str, str]] = []
    if info.video:
        v = info.video
        prof = v.profile
        lvl = v.level_text
        suffix = f" {prof} @ {lvl}" if (prof and lvl) else (f" {prof}" if prof else "")
        fps_txt = f"{v.fps:g} FPS" if v.fps else ""
        if fps_txt and v.fps_mode_text:
            fps_txt = f"{fps_txt}（{v.fps_mode_text}）"
        v_size = info.stream_bytes(v)
        v_share = info.stream_share(v)
        v_dict = {
            "index": v.index,
            "codec_name": v.codec_name,
            "codec_display": f"{_codec_display(v.codec_name)}{suffix}",
            "width": v.width,
            "height": v.height,
            "resolution": v.resolution,
            "aspect_ratio": v.aspect_ratio_text,
            "sample_aspect_ratio": v.sample_aspect_ratio,
            "fps": v.fps,
            "fps_text": fps_txt,
            "color_space": " · ".join(x for x in (v.color_space_text, v.chroma_text) if x),
            "bit_depth": v.bit_depth_text,
            "field_order": v.field_order_text,
            "bit_rate": v.bit_rate,
            "bit_rate_text": _fmt_bitrate(v.bit_rate),
            "stream_size_text": f"{_fmt_size_iec(v_size)}（占 {v_share:.0%}）" if v_size else "",
            "nb_frames": v.nb_frames,
            "nb_frames_text": f"{v.nb_frames:,}" if v.nb_frames else "",
            "creation_text": v.creation_text,
            "pix_fmt": v.pix_fmt,
            "label": v.label,
        }
        color_rows = [
            {"label": cap, "value": val}
            for cap, val in (
                ("色彩范围", v.color_range_text),
                ("色彩原色", v.color_primaries),
                ("传输特性", v.color_transfer),
                ("矩阵系数", v.color_space),
            )
            if val
        ]

    audios = []
    for a in info.audios:
        a_size = info.stream_bytes(a)
        a_share = info.stream_share(a)
        audios.append({
            "index": a.index,
            "codec_name": a.codec_name,
            "codec_display": _codec_display(a.codec_name) + (f" · {a.profile}" if a.profile else ""),
            "channels": a.channels,
            "channel_layout": a.channel_layout,
            "channel_text": f"{a.channel_text}（{a.channels}ch）" if a.channels else a.channel_text,
            "sample_rate": a.sample_rate,
            "sample_rate_text": f"{a.sample_rate / 1000:g} kHz" if a.sample_rate else "",
            "bit_depth": a.bit_depth_text,
            "bit_rate": a.bit_rate,
            "bit_rate_text": _fmt_bitrate(a.bit_rate),
            "stream_size_text": f"{_fmt_size_iec(a_size)}（占 {a_share:.0%}）" if a_size else "",
            "language": a.language,
            "title": a.title,
            "is_default": a.is_default,
            "label": a.label,
        })

    subtitles = []
    for s in info.subtitles:
        subtitles.append({
            "index": s.index,
            "codec_name": s.codec_name,
            "codec_display": _codec_display(s.codec_name),
            "language": s.language or "未标注",
            "title": s.title,
            "is_default": s.is_default,
            "is_text": is_text_subtitle(s.codec_name),
            "label": s.label,
        })

    return {
        "path": str(info.path),
        "name": info.path.name,
        "ok": info.ok,
        "error": info.error,
        "is_video": info.is_video,
        "summary": info.summary,
        "duration": info.duration,
        "duration_text": _fmt_duration_ms(info.duration) or human_duration(info.duration),
        "duration_short": human_duration(info.duration),
        "size": info.size,
        "size_text": _fmt_size_iec(info.size) or human_size(info.size),
        "size_human": human_size(info.size),
        "format_name": info.format_name,
        "format_long_name": info.format_long_name,
        "bit_rate": info.bit_rate,
        "bit_rate_text": _fmt_bitrate(info.bit_rate),
        "encoder": info.encoder,
        "video": v_dict,
        "audios": audios,
        "subtitles": subtitles,
        "color": color_rows,
        "sidecar_subtitles": sidecar_subs,
        "sidecar_cover": str(sidecar_cover) if sidecar_cover else "",
        "text_export": build_info_text(info) if info.ok else "",
    }


def task_to_dict(task: Task) -> dict[str, Any]:
    """序列化队列任务供 API / WebSocket 推送。"""
    src_size = 0
    try:
        if task.src.exists():
            src_size = task.src.stat().st_size
    except OSError:
        pass
    dst_exists = False
    try:
        dst_exists = task.dst.exists()
    except OSError:
        pass
    return {
        "id": task.id,
        "name": task.name,
        "kind": task.kind.value,
        "kind_label": task.kind_label,
        "status": task.status.value,
        "status_label": task.status_label,
        "progress": round(task.progress, 4),
        "speed": task.speed,
        "eta": task.eta,
        "eta_text": human_duration(task.eta) if task.eta >= 0 else "—",
        "message": task.message,
        "error": task.error,
        "src": str(task.src),
        "dst": str(task.dst),
        "dst_name": task.dst.name,
        "dst_exists": dst_exists,
        "sources": [str(p) for p in task.sources],
        "src_size": src_size,
        "src_size_text": human_size(src_size) if src_size else "—",
        "out_size": task.out_size,
        "out_size_text": human_size(task.out_size) if task.out_size else "—",
        "ratio": round(task.ratio, 4) if task.ratio else 0.0,
        "ratio_text": f"{task.ratio:.0%}" if task.ratio else "—",
        "elapsed": round(task.elapsed, 1),
        "elapsed_text": human_duration(task.elapsed) if task.started else "—",
        "created": task.created,
        "started": task.started,
        "finished": task.finished,
        "is_finished": task.is_finished,
        "is_active": task.is_active,
        "is_sample": task.is_sample,
        "size_target_bytes": task.size_target_bytes,
        "expected_bytes": task.expected_bytes,
        "correction_round": task.correction_round,
        "cover": str(task.cover) if task.cover else "",
        "extra_audio": str(task.extra_audio) if task.extra_audio else "",
        "log": list(task.log),
    }


def _file_kind(suffix: str) -> str:
    ext = suffix.lower()
    if ext in VIDEO_EXTS:
        return "video"
    if ext in AUDIO_EXTS:
        return "audio"
    if ext in SUB_EXTS:
        return "subtitle"
    if ext in COVER_EXTS:
        return "image"
    return "other"


def browse_directory(raw_path: str = "", kind: str = "all",
                     extra_roots: list[Path] | None = None) -> dict[str, Any]:
    """浏览 NAS 挂载目录，返回目录树面包屑与当前文件夹内容。"""
    root = media_root_dir()
    target = root if not raw_path else resolve_safe_path(raw_path, extra_roots=extra_roots)
    if target.is_file():
        target = target.parent
    if not target.exists():
        raise FileNotFoundError(f"目录不存在：{target}")

    allowed_exts: set[str] | None = None
    if kind == "video":
        allowed_exts = VIDEO_EXTS
    elif kind == "audio":
        allowed_exts = AUDIO_EXTS
    elif kind == "media":
        allowed_exts = VIDEO_EXTS | AUDIO_EXTS
    elif kind == "image":
        allowed_exts = set(COVER_EXTS)
    elif kind == "subtitle":
        allowed_exts = SUB_EXTS

    dirs: list[dict[str, Any]] = []
    files: list[dict[str, Any]] = []

    entries = sorted(target.iterdir(), key=lambda p: (not p.is_dir(), p.name.lower()))
    for entry in entries:
        if entry.name.startswith("."):
            continue
        try:
            if entry.is_dir():
                dirs.append({
                    "name": entry.name,
                    "path": str(entry),
                    "is_dir": True,
                })
            elif entry.is_file():
                ext = entry.suffix.lower()
                if allowed_exts is not None and ext not in allowed_exts:
                    continue
                stat = entry.stat()
                files.append({
                    "name": entry.name,
                    "path": str(entry),
                    "is_dir": False,
                    "ext": ext,
                    "kind": _file_kind(ext),
                    "size": stat.st_size,
                    "size_text": human_size(stat.st_size),
                    "mtime": int(stat.st_mtime),
                })
        except OSError:
            continue

    breadcrumbs: list[dict[str, str]] = []
    try:
        rel = target.resolve().relative_to(root)
        breadcrumbs.append({"name": root.name or "/", "path": str(root)})
        cur = root
        for part in rel.parts:
            cur = cur / part
            breadcrumbs.append({"name": part, "path": str(cur)})
    except ValueError:
        breadcrumbs.append({"name": target.name or str(target), "path": str(target)})

    parent_path = ""
    if target.resolve() != root:
        try:
            target.parent.resolve().relative_to(root)
            parent_path = str(target.parent.resolve())
        except ValueError:
            parent_path = ""

    return {
        "root": str(root),
        "current": str(target),
        "parent": parent_path,
        "breadcrumbs": breadcrumbs,
        "dirs": dirs,
        "files": files,
    }
