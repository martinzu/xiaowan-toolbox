"""FastAPI Web 服务与 WebSocket 实时推送层（NAS / Docker 单容器）。"""

from __future__ import annotations

import asyncio
from contextlib import asynccontextmanager
from dataclasses import asdict
import json
from pathlib import Path
from typing import Any, Literal
import uuid

from fastapi import FastAPI, HTTPException, Query, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from ..context import AppContext
from ..core.commands import (
    SAMPLE_SECONDS,
    estimate_output_size_mb,
    guess_channel_role,
    merge_layout_text,
    merge_roles,
    merge_slot_order,
    resolve_downmix_format,
    sample_span,
    truncated_info,
)
from ..core.config import AppConfig
from ..core.ffmpeg import MediaInfo, probe
from ..core.pipeline import (
    build_audio_task,
    build_compress_task,
    build_downmix_task,
    build_extract_tasks,
    build_merge_downmix_task,
    build_remux_task,
)
from ..core.presets import (
    AUDIO_BITRATES,
    AUDIO_FORMATS,
    CHANNEL_OPTIONS,
    CONTAINER_LABEL,
    COVER_SUPPORT,
    CUSTOM_PRESET_NAME_MAX,
    DOWNMIX_BITRATES,
    DOWNMIX_FORMATS,
    DOWNMIX_PRESETS,
    DOWNMIX_SAMPLE_RATES,
    FPS_OPTIONS,
    MERGE_LAYOUTS,
    PIX_FMT_OPTIONS,
    PRESETS,
    REMUX_CONTAINERS,
    ROLE_NAME,
    SAMPLE_RATES,
    SCALE_OPTIONS,
    TUNE_OPTIONS,
    X264_PRESETS,
    Container,
    DownmixSettings,
    RateMode,
    VideoSettings,
    build_custom_preset,
    custom_presets_from_config,
    estimate_audio_mb,
    export_presets_payload,
    format_size_mb,
    import_presets_payload,
    preset_summary,
    settings_from_dict,
    settings_to_dict,
    used_preset_names,
)
from ..core.quality import assess as assess_quality, describe as describe_quality
from ..core.services import (
    USE_CASES,
    audio_compat_warning,
    browse_directory,
    codec_capabilities,
    format_media_info_payload,
    task_to_dict,
)
from ..core.size_budget import (
    Feasibility,
    container_overhead,
    describe_budget,
    estimate_output_bytes,
    solve as solve_budget,
)
from ..core.size_service import build_size_task, discard_task_files
from ..core.utils import (
    AUDIO_EXTS,
    VIDEO_EXTS,
    collect_media_files,
    human_size,
    media_root_dir,
    resolve_safe_path,
)

STATIC_DIR = Path(__file__).resolve().parent / "static"


# --------------------------------------------------------------------------- #
# WebSocket 连接管理 & MediaInfo 缓存
# --------------------------------------------------------------------------- #

class _Hub:
    def __init__(self) -> None:
        self.clients: set[WebSocket] = set()
        self.loop: asyncio.AbstractEventLoop | None = None

    def bind(self, loop: asyncio.AbstractEventLoop) -> None:
        self.loop = loop

    def broadcast_threadsafe(self, payload: dict[str, Any]) -> None:
        loop = self.loop
        if loop is None or loop.is_closed():
            return
        loop.call_soon_threadsafe(asyncio.create_task, self.broadcast(payload))

    async def broadcast(self, payload: dict[str, Any]) -> None:
        if not self.clients:
            return
        dead: list[WebSocket] = []
        text = json.dumps(payload, ensure_ascii=False)
        for ws in list(self.clients):
            try:
                await ws.send_text(text)
            except Exception:
                dead.append(ws)
        for ws in dead:
            self.clients.discard(ws)


hub = _Hub()
ctx = AppContext()
_probe_cache: dict[str, tuple[float, MediaInfo]] = {}


def _extra_allowed_roots() -> list[Path]:
    roots: list[Path] = []
    if ctx.config.output_dir:
        roots.append(Path(ctx.config.output_dir))
    return roots


def _safe_path(raw: str) -> Path:
    try:
        return resolve_safe_path(raw, extra_roots=_extra_allowed_roots())
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


def _get_media_info(path: Path) -> MediaInfo:
    key = str(path.resolve())
    try:
        mtime = path.stat().st_mtime
    except OSError:
        return probe(ctx.env, path)
    cached = _probe_cache.get(key)
    if cached and abs(cached[0] - mtime) < 1e-6:
        return cached[1]
    info = probe(ctx.env, path)
    if info.ok:
        _probe_cache[key] = (mtime, info)
    return info


def _env_summary() -> dict[str, Any]:
    return {
        "ready": ctx.env.ready,
        "ffmpeg": ctx.env.ffmpeg or "",
        "ffprobe": ctx.env.ffprobe or "",
        "has_probe": ctx.env.has_probe,
        "version": ctx.env.version,
        "startup_error": ctx.env.startup_error,
        "media_root": str(media_root_dir()),
    }


def _queue_summary() -> dict[str, Any]:
    tasks = ctx.queue.tasks
    return {
        "paused": ctx.queue.paused,
        "running": ctx.queue.running_count(),
        "waiting": ctx.queue.waiting_count(),
        "total": len(tasks),
        "tasks": [task_to_dict(t) for t in tasks],
    }


# --------------------------------------------------------------------------- #
# 事件桥接
# --------------------------------------------------------------------------- #

def _wire_signals() -> None:
    def on_added(tid: str) -> None:
        t = ctx.queue.get(tid)
        if t:
            hub.broadcast_threadsafe({"type": "task_added", "task": task_to_dict(t)})

    def on_updated(tid: str) -> None:
        t = ctx.queue.get(tid)
        if t:
            hub.broadcast_threadsafe({"type": "task_updated", "task": task_to_dict(t)})

    def on_removed(tid: str) -> None:
        hub.broadcast_threadsafe({"type": "task_removed", "task_id": tid})

    def on_empty() -> None:
        hub.broadcast_threadsafe({"type": "queue_empty"})

    def on_env() -> None:
        hub.broadcast_threadsafe({"type": "env_changed", "env": _env_summary()})

    def on_cfg() -> None:
        hub.broadcast_threadsafe({"type": "config_changed", "config": asdict(ctx.config)})

    ctx.queue.taskAdded.connect(on_added)
    ctx.queue.taskUpdated.connect(on_updated)
    ctx.queue.taskRemoved.connect(on_removed)
    ctx.queue.queueEmpty.connect(on_empty)
    ctx.envChanged.connect(on_env)
    ctx.configChanged.connect(on_cfg)


_wire_signals()


@asynccontextmanager
async def lifespan(_app: FastAPI):
    hub.bind(asyncio.get_running_loop())
    yield


app = FastAPI(title="小丸工具箱 Web", version="2.3.0-web", lifespan=lifespan)


# --------------------------------------------------------------------------- #
# 请求体定义
# --------------------------------------------------------------------------- #

class MkdirReq(BaseModel):
    parent: str = ""
    name: str


class CollectReq(BaseModel):
    paths: list[str]
    kind: str = "media"  # video / audio / media
    recursive: bool = False


class ProbeReq(BaseModel):
    paths: list[str]


class VideoSettingsPayload(BaseModel):
    codec: str = "libx264"
    rate_mode: str = "crf"
    crf: float = 23.0
    bitrate_kbps: int = 2000
    preset: str = "medium"
    tune: str = ""
    profile: str = ""
    scale_height: int = 0
    fps: str = ""
    audio_codec: str = "copy"
    audio_bitrate_kbps: int = 128
    audio_channels: int = 0
    container: str = "mp4"
    faststart: bool = True
    pix_fmt: str = ""
    keep_metadata: bool = True

    def to_settings(self) -> VideoSettings:
        return settings_from_dict(self.model_dump())


class CompressEstimateReq(BaseModel):
    path: str
    mode: str = "preset"  # preset / size
    settings: VideoSettingsPayload
    target_size_mb: float = 0.0
    audio_mode: str = "aac"
    allow_audio_shrink: bool = False
    policy: str = "strict"


class CompressSubmitReq(BaseModel):
    paths: list[str]
    mode: str = "preset"  # preset / size
    settings: VideoSettingsPayload
    target_size_mb: float = 0.0
    audio_mode: str = "aac"
    allow_audio_shrink: bool = False
    policy: str = "strict"
    fill_target: bool = False
    sample_seconds: int = 0  # >0 时启用试压


class ExtractSubmitReq(BaseModel):
    mode: str = "streams"  # streams / audio
    # mode=streams: [{"path": "...", "selections": [["video", 0], ["audio", 1]]}]
    items: list[dict[str, Any]] = Field(default_factory=list)
    # mode=audio:
    paths: list[str] = Field(default_factory=list)
    format_key: str = "mp3"
    bitrate_kbps: int = 320
    sample_rate: int = 0
    channels: int = 0


class DownmixSettingsPayload(BaseModel):
    target_channels: int = 2
    center_gain_db: float = -3.0
    surround_gain_db: float = -3.0
    include_lfe: bool = False
    lfe_gain_db: float = -6.0
    dialog_compress: bool = False
    normalize_loudness: bool = False
    loudness_lufs: float = -16.0
    prevent_clip: bool = True
    container: str = "auto"
    audio_bitrate_kbps: int = 192
    sample_rate: int = 0
    mode_key: str = "standard"

    def to_settings(self) -> DownmixSettings:
        return DownmixSettings(**self.model_dump())


class DownmixEstimateReq(BaseModel):
    paths: list[str]
    merge: bool = False
    settings: DownmixSettingsPayload


class DownmixGuessReq(BaseModel):
    paths: list[str]
    layout: str = "auto"


class DownmixSubmitReq(BaseModel):
    paths: list[str]
    merge: bool = False
    layout: str = "auto"
    roles: list[str] = Field(default_factory=list)
    stream_index: int | None = None
    settings: DownmixSettingsPayload


class RemuxSubmitReq(BaseModel):
    paths: list[str]
    container: str = "mp4"
    audio_mode: str = "all"
    audio_codec: str = "copy"
    audio_bitrate_kbps: int = 192
    audio_sample_rate: int = 0
    audio_channels: int = 0
    embed_subtitles: bool = False
    faststart: bool = True
    auto_cover: bool = False
    fallback_cover: str = ""
    drop_source_cover: bool = False
    extra_audio: str = ""
    extra_audio_replace: bool = True
    extra_audio_fill: str = "loop"
    extra_audio_lang: str = ""
    audio_tracks: list[int] | None = None
    subtitle_tracks: list[int] | None = None
    default_audio: int | None = None
    default_subtitle: int | None = None
    default_external_subtitle: bool = False
    external_subtitle_language: Literal["", "chi", "eng"] = ""


class SettingsUpdateReq(BaseModel):
    ffmpeg_path: str | None = None
    ffprobe_path: str | None = None
    output_mode: str | None = None
    output_dir: str | None = None
    filename_suffix: str | None = None
    filename_clean: bool | None = None
    overwrite: bool | None = None
    concurrency: int | None = None
    background_mode: bool | None = None
    theme: str | None = None
    last_preset: str | None = None
    last_downmix_preset: str | None = None


class CustomPresetReq(BaseModel):
    name: str
    video: VideoSettingsPayload


class ImportPresetsReq(BaseModel):
    payload: Any


# --------------------------------------------------------------------------- #
# 基础信息与能力路由
# --------------------------------------------------------------------------- #

@app.get("/api/health")
def api_health() -> dict[str, Any]:
    return {"ok": True, "env": _env_summary()}


@app.get("/api/capabilities")
def api_capabilities() -> dict[str, Any]:
    caps = codec_capabilities(ctx.env)
    custom = custom_presets_from_config(ctx.config.custom_presets)

    def _ser_preset(p, is_custom: bool = False) -> dict[str, Any]:
        return {
            "key": p.key,
            "name": p.name,
            "tagline": p.tagline,
            "detail": p.detail,
            "is_custom": is_custom,
            "video": settings_to_dict(p.video),
        }

    return {
        "env": _env_summary(),
        "codecs": caps["codecs"],
        "audio_codecs": caps["audio_codecs"],
        "sample_seconds_options": caps["sample_seconds_options"],
        "use_cases": USE_CASES,
        "presets": [_ser_preset(p, False) for p in PRESETS],
        "custom_presets": [_ser_preset(p, True) for p in custom],
        "x264_presets": X264_PRESETS,
        "tune_options": [{"key": k, "label": v} for k, v in TUNE_OPTIONS],
        "scale_options": [{"value": k, "label": v} for k, v in SCALE_OPTIONS],
        "pix_fmt_options": [{"key": k, "label": v} for k, v in PIX_FMT_OPTIONS],
        "fps_options": [{"key": k, "label": v} for k, v in FPS_OPTIONS],
        "containers": [
            {"key": c.value, "label": CONTAINER_LABEL[c]} for c in Container
        ],
        "audio_formats": [
            {"key": k, "label": lbl, "codec": codec, "default_bitrate": br}
            for k, lbl, codec, br in AUDIO_FORMATS
        ],
        "audio_bitrates": AUDIO_BITRATES,
        "sample_rates": [{"value": k, "label": v} for k, v in SAMPLE_RATES],
        "channel_options": [{"value": k, "label": v} for k, v in CHANNEL_OPTIONS],
        "remux_containers": [
            {
                "key": c.value,
                "name": name,
                "desc": desc,
                "cover_support": COVER_SUPPORT.get(c, "none"),
            }
            for c, name, desc in REMUX_CONTAINERS
        ],
        "downmix_presets": [
            {
                "key": p.key,
                "name": p.name,
                "tagline": p.tagline,
                "detail": p.detail,
                "settings": asdict(p.settings),
            }
            for p in DOWNMIX_PRESETS
        ],
        "downmix_formats": [
            {"key": k, "label": lbl, "desc": desc} for k, lbl, desc in DOWNMIX_FORMATS
        ],
        "downmix_bitrates": DOWNMIX_BITRATES,
        "downmix_sample_rates": [
            {"value": k, "label": v} for k, v in DOWNMIX_SAMPLE_RATES
        ],
        "merge_layouts": [{"key": k, "label": v} for k, v in MERGE_LAYOUTS],
        "role_names": ROLE_NAME,
    }


# --------------------------------------------------------------------------- #
# NAS 文件浏览与探测
# --------------------------------------------------------------------------- #

@app.get("/api/fs/list")
def api_fs_list(
    path: str = Query(default=""),
    kind: str = Query(default="all"),
) -> dict[str, Any]:
    try:
        return browse_directory(path, kind=kind, extra_roots=_extra_allowed_roots())
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc


@app.post("/api/fs/collect")
def api_fs_collect(req: CollectReq) -> dict[str, Any]:
    safe_inputs = [str(_safe_path(p)) for p in req.paths]
    exts = VIDEO_EXTS if req.kind == "video" else (
        AUDIO_EXTS if req.kind == "audio" else (VIDEO_EXTS | AUDIO_EXTS)
    )
    collected = collect_media_files(safe_inputs, exts, recursive=req.recursive)
    return {
        "files": [
            {
                "path": str(p),
                "name": p.name,
                "size": p.stat().st_size if p.exists() else 0,
                "size_text": human_size(p.stat().st_size) if p.exists() else "—",
            }
            for p in collected
        ]
    }


@app.post("/api/fs/mkdir")
def api_fs_mkdir(req: MkdirReq) -> dict[str, Any]:
    name = (req.name or "").strip().replace("/", "_").replace("\\", "_")
    if not name or name in (".", ".."):
        raise HTTPException(status_code=400, detail="文件夹名称无效")
    base = media_root_dir() if not req.parent else _safe_path(req.parent)
    target = (base / name).resolve()
    _safe_path(str(target))
    target.mkdir(parents=True, exist_ok=True)
    return {"path": str(target), "name": target.name}


@app.post("/api/probe")
def api_probe(req: ProbeReq) -> dict[str, Any]:
    items = []
    for raw in req.paths:
        p = _safe_path(raw)
        info = _get_media_info(p)
        items.append(format_media_info_payload(info))
    return {"items": items}


# --------------------------------------------------------------------------- #
# 视频压缩（常用预设 / 按文件大小 / 试压）
# --------------------------------------------------------------------------- #

@app.post("/api/compress/estimate")
def api_compress_estimate(req: CompressEstimateReq) -> dict[str, Any]:
    p = _safe_path(req.path)
    info = _get_media_info(p)
    vs = req.settings.to_settings()
    if req.mode == "size":
        target_mb = max(0.01, float(req.target_size_mb))
        budget = solve_budget(
            info,
            target_mb,
            vs.container.value,
            audio_mode=req.audio_mode,
            audio_kbps=vs.audio_bitrate_kbps,
            allow_audio_shrink=req.allow_audio_shrink,
        )
        qa = (
            assess_quality(info, budget.video_kbps, vs.scale_height, vs.codec)
            if budget.ok
            else None
        )
        expected_bytes = estimate_output_bytes(budget) if budget.ok else 0
        if budget.ok and req.policy == "fast":
            expected_bytes = int(budget.target_bytes * 0.97)
        audio_warn = audio_compat_warning(vs.container.value, req.audio_mode, info)
        ov_fixed, ov_ratio = container_overhead(vs.container.value, target_mb)
        return {
            "mode": "size",
            "ok": budget.ok,
            "feasibility": budget.feasibility.value,
            "reason": budget.reason,
            "suggestions": budget.suggestions,
            "video_kbps": budget.video_kbps,
            "audio_kbps": budget.audio_kbps,
            "audio_streams": budget.audio_streams,
            "expected_bytes": expected_bytes,
            "expected_text": human_size(expected_bytes) if expected_bytes else "—",
            "budget_desc": describe_budget(budget),
            "overhead_text": f"容器预留约 {human_size(ov_fixed)} + {ov_ratio * 100:.1f}%",
            "quality": {
                "level": qa.level.value if qa else "",
                "headline": describe_quality(qa) if qa else "",
                "detail": qa.reason if qa else "",
                "suggested_height": qa.suggest_height if qa else 0,
                "bpp": round(qa.bpp, 4) if qa else 0.0,
            } if qa else None,
            "audio_warning": audio_warn,
        }

    est_mb = estimate_output_size_mb(vs, info, target_size_mb=0.0)
    return {
        "mode": "preset",
        "estimated_mb": round(est_mb, 2),
        "estimated_text": format_size_mb(est_mb) if est_mb > 0 else "—",
        "src_size_text": human_size(info.size) if info and info.size else "—",
    }


@app.post("/api/compress/submit")
def api_compress_submit(req: CompressSubmitReq) -> dict[str, Any]:
    if not ctx.env.ready:
        raise HTTPException(status_code=400, detail="未找到 ffmpeg，请检查环境配置")
    if not req.paths:
        raise HTTPException(status_code=400, detail="请先选择要处理的视频文件")

    vs = req.settings.to_settings()
    created: list[dict[str, Any]] = []
    rejected: list[dict[str, str]] = []

    for raw in req.paths:
        src = _safe_path(raw)
        info = _get_media_info(src)
        clip = None
        task_info = info
        suffix = None
        if req.sample_seconds > 0:
            ss, dur = sample_span(info, int(req.sample_seconds))
            if dur > 0:
                clip = (ss, dur)
                task_info = truncated_info(info, int(req.sample_seconds))
                suffix = "_试压"

        if req.mode == "size":
            # 试压时按整片比例缩放目标体积，才能真实反映目标码率下的画质
            target_mb = float(req.target_size_mb)
            if clip and info and info.duration > 0:
                target_mb = target_mb * (clip[1] / info.duration)
            task = build_size_task(
                ctx,
                src,
                task_info,
                vs,
                target_mb,
                audio_mode=req.audio_mode,
                allow_audio_shrink=req.allow_audio_shrink,
                policy=req.policy,
                fill_target=req.fill_target,
                suffix=suffix,
                clip=clip,
            )
            if not task.steps:
                discard_task_files(task)
                rejected.append({"path": str(src), "reason": task.message or "目标体积不可行"})
                continue
        else:
            task = build_compress_task(
                ctx,
                src,
                task_info,
                vs,
                suffix=suffix,
                clip=clip,
            )
        ctx.queue.add(task)
        created.append(task_to_dict(task))

    return {"created": created, "rejected": rejected}


# --------------------------------------------------------------------------- #
# 抽取拆分 / 音频转换
# --------------------------------------------------------------------------- #

@app.post("/api/extract/submit")
def api_extract_submit(req: ExtractSubmitReq) -> dict[str, Any]:
    if not ctx.env.ready:
        raise HTTPException(status_code=400, detail="未找到 ffmpeg")

    created: list[dict[str, Any]] = []
    if req.mode == "streams":
        for item in req.items:
            raw_path = item.get("path", "")
            raw_sels = item.get("selections") or []
            if not raw_path or not raw_sels:
                continue
            src = _safe_path(raw_path)
            info = _get_media_info(src)
            selections = [(str(k), int(idx)) for k, idx in raw_sels]
            tasks = build_extract_tasks(ctx, src, info, selections, suffix="")
            for t in tasks:
                ctx.queue.add(t)
                created.append(task_to_dict(t))
    else:
        fmt_row = next((r for r in AUDIO_FORMATS if r[0] == req.format_key), None)
        if not fmt_row:
            raise HTTPException(status_code=400, detail=f"未知音频格式：{req.format_key}")
        ext_key, _lbl, codec, _def_br = fmt_row
        out_ext = "m4a" if ext_key == "aac" else ("mka" if ext_key == "copy" else ext_key)
        for raw in req.paths:
            src = _safe_path(raw)
            info = _get_media_info(src)
            if ext_key == "copy" and info.audios:
                from ..core.commands import audio_ext_for
                out_ext = audio_ext_for(info.audios[0].codec_name).lstrip(".")
            t = build_audio_task(
                ctx,
                src,
                info,
                out_ext,
                codec,
                int(req.bitrate_kbps),
                sample_rate=int(req.sample_rate),
                channels=int(req.channels),
            )
            ctx.queue.add(t)
            created.append(task_to_dict(t))

    if not created:
        raise HTTPException(status_code=400, detail="没有生成任何可执行任务，请检查文件与勾选流")
    return {"created": created}


# --------------------------------------------------------------------------- #
# 声道下混 & 多轨合并下混
# --------------------------------------------------------------------------- #

@app.post("/api/downmix/estimate")
def api_downmix_estimate(req: DownmixEstimateReq) -> dict[str, Any]:
    if not req.paths:
        return {"estimated_text": "—", "format_text": ""}
    ds = req.settings.to_settings()
    first = _safe_path(req.paths[0])
    info = _get_media_info(first)

    if req.merge:
        ext, codec, def_br = resolve_downmix_format(ds.container, first, None)
        if (ds.container or "auto").lower() == "auto":
            ext, codec, def_br = "m4a", "aac", 256
        infos = [_get_media_info(_safe_path(p)) for p in req.paths]
        dur = max((i.duration for i in infos if i.duration), default=0.0)
        rate = ds.sample_rate or 48000
        mb = estimate_audio_mb(dur, codec, ds.audio_bitrate_kbps or def_br, ds.target_channels, rate)
        return {
            "ext": ext,
            "codec": codec,
            "estimated_mb": round(mb, 2),
            "estimated_text": format_size_mb(mb) if mb > 0 else "—",
            "note": "多轨合并只输出纯音频文件",
        }

    ext, codec, def_br = resolve_downmix_format(ds.container, first, info)
    has_video = bool(info and info.video) and ext in {"mp4", "mkv", "mov", "webm", "avi", "ts", "flv"}
    audio_mb = estimate_audio_mb(
        info.duration,
        codec,
        ds.audio_bitrate_kbps or def_br,
        ds.target_channels,
        ds.sample_rate or (info.audios[0].sample_rate if info.audios else 48000),
    )
    video_mb = 0.0
    if has_video and info.video:
        v_bytes = info.stream_bytes(info.video)
        if v_bytes:
            video_mb = v_bytes / 1024.0 / 1024.0
        elif info.size:
            video_mb = max(0.0, info.size / 1024.0 / 1024.0 * 0.85)
    total_mb = video_mb + audio_mb
    return {
        "ext": ext,
        "codec": codec,
        "has_video": has_video,
        "estimated_mb": round(total_mb, 2),
        "estimated_text": format_size_mb(total_mb) if total_mb > 0 else "—",
        "audio_mb_text": format_size_mb(audio_mb) if audio_mb > 0 else "—",
    }


@app.post("/api/downmix/guess_roles")
def api_downmix_guess_roles(req: DownmixGuessReq) -> dict[str, Any]:
    paths = [_safe_path(p) for p in req.paths]
    roles = merge_roles(req.layout, len(paths))
    stems = [p.stem for p in paths]
    guessed = [guess_channel_role(s, roles or None) for s in stems]
    order = merge_slot_order(stems, roles) if roles else None
    sorted_paths = [str(paths[i]) for i in order] if order else [str(p) for p in paths]
    return {
        "roles": roles,
        "layout_text": merge_layout_text(req.layout, len(paths)),
        "guessed": guessed,
        "needs_reorder": bool(order and order != list(range(len(paths)))),
        "sorted_paths": sorted_paths,
    }


@app.post("/api/downmix/submit")
def api_downmix_submit(req: DownmixSubmitReq) -> dict[str, Any]:
    if not ctx.env.ready:
        raise HTTPException(status_code=400, detail="未找到 ffmpeg")
    if not req.paths:
        raise HTTPException(status_code=400, detail="请先选择要处理的媒体文件")
    ds = req.settings.to_settings()
    created: list[dict[str, Any]] = []

    if req.merge:
        srcs = [_safe_path(p) for p in req.paths]
        infos = [_get_media_info(p) for p in srcs]
        roles = req.roles or merge_roles(req.layout, len(srcs))
        if len(roles) != len(srcs):
            raise HTTPException(
                status_code=400,
                detail=f"文件数量（{len(srcs)}）与声道布局槽位数不匹配，请检查文件数或选择对应声道布局",
            )
        task = build_merge_downmix_task(ctx, srcs, infos, roles, ds)
        if task is None:
            raise HTTPException(status_code=400, detail="无法构造多轨合并任务")
        ctx.queue.add(task)
        created.append(task_to_dict(task))
    else:
        for raw in req.paths:
            src = _safe_path(raw)
            info = _get_media_info(src)
            task = build_downmix_task(ctx, src, info, ds, stream_index=req.stream_index)
            ctx.queue.add(task)
            created.append(task_to_dict(task))
    return {"created": created}


# --------------------------------------------------------------------------- #
# 封装混流
# --------------------------------------------------------------------------- #

@app.post("/api/remux/submit")
def api_remux_submit(req: RemuxSubmitReq) -> dict[str, Any]:
    if not ctx.env.ready:
        raise HTTPException(status_code=400, detail="未找到 ffmpeg")
    if not req.paths:
        raise HTTPException(status_code=400, detail="请先选择媒体文件")
    try:
        container = Container(req.container)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=f"不支持的容器：{req.container}") from exc

    fallback_cover = _safe_path(req.fallback_cover) if req.fallback_cover else None
    extra_audio = _safe_path(req.extra_audio) if req.extra_audio else None

    created: list[dict[str, Any]] = []
    for raw in req.paths:
        src = _safe_path(raw)
        info = _get_media_info(src)
        try:
            task = build_remux_task(
                ctx,
                src,
                info,
                container,
                audio_mode=req.audio_mode,
                audio_codec=req.audio_codec,
                audio_bitrate_kbps=req.audio_bitrate_kbps,
                audio_sample_rate=req.audio_sample_rate,
                audio_channels=req.audio_channels,
                embed_subtitles=req.embed_subtitles,
                faststart=req.faststart,
                auto_cover=req.auto_cover,
                fallback_cover=fallback_cover,
                drop_source_cover=req.drop_source_cover,
                extra_audio=extra_audio,
                extra_audio_replace=req.extra_audio_replace,
                extra_audio_fill=req.extra_audio_fill,
                extra_audio_lang=req.extra_audio_lang,
                audio_tracks=req.audio_tracks,
                subtitle_tracks=req.subtitle_tracks,
                default_audio=req.default_audio,
                default_subtitle=req.default_subtitle,
                default_external_subtitle=req.default_external_subtitle,
                external_subtitle_language=req.external_subtitle_language,
            )
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        ctx.queue.add(task)
        created.append(task_to_dict(task))
    return {"created": created}


# --------------------------------------------------------------------------- #
# 任务队列控制
# --------------------------------------------------------------------------- #

@app.get("/api/tasks")
def api_tasks() -> dict[str, Any]:
    return _queue_summary()


@app.post("/api/tasks/{task_id}/cancel")
def api_task_cancel(task_id: str) -> dict[str, Any]:
    if not ctx.queue.get(task_id):
        raise HTTPException(status_code=404, detail="任务不存在")
    ctx.queue.cancel(task_id)
    return {"ok": True}


@app.post("/api/tasks/{task_id}/retry")
def api_task_retry(task_id: str) -> dict[str, Any]:
    if not ctx.queue.get(task_id):
        raise HTTPException(status_code=404, detail="任务不存在")
    ctx.queue.retry(task_id)
    return {"ok": True}


@app.delete("/api/tasks/{task_id}")
def api_task_delete(task_id: str) -> dict[str, Any]:
    if not ctx.queue.get(task_id):
        raise HTTPException(status_code=404, detail="任务不存在")
    ctx.queue.remove(task_id)
    return {"ok": True}


@app.get("/api/tasks/{task_id}/download")
def api_task_download(task_id: str):
    task = ctx.queue.get(task_id)
    if not task:
        raise HTTPException(status_code=404, detail="任务不存在")
    if not task.dst.is_file():
        raise HTTPException(status_code=404, detail="输出文件尚未生成或已被移除")
    return FileResponse(path=str(task.dst), filename=task.dst.name)


@app.post("/api/queue/start")
def api_queue_start() -> dict[str, Any]:
    ctx.queue.start()
    return {"paused": ctx.queue.paused}


@app.post("/api/queue/pause")
def api_queue_pause() -> dict[str, Any]:
    ctx.queue.pause()
    return {"paused": ctx.queue.paused}


@app.post("/api/queue/clear_finished")
def api_queue_clear_finished() -> dict[str, Any]:
    ctx.queue.clear_finished()
    return {"ok": True}


@app.post("/api/queue/clear_all")
def api_queue_clear_all() -> dict[str, Any]:
    ctx.queue.clear_all()
    return {"ok": True}


# --------------------------------------------------------------------------- #
# 配置与自定义预设
# --------------------------------------------------------------------------- #

@app.get("/api/settings")
def api_get_settings() -> dict[str, Any]:
    return {"config": asdict(ctx.config), "env": _env_summary()}


@app.put("/api/settings")
def api_put_settings(req: SettingsUpdateReq) -> dict[str, Any]:
    data = req.model_dump(exclude_none=True)
    need_refresh = False
    if "output_dir" in data and data["output_dir"]:
        _safe_path(data["output_dir"])
    for key, val in data.items():
        if key in ("ffmpeg_path", "ffprobe_path") and getattr(ctx.config, key) != val:
            need_refresh = True
        if key == "concurrency":
            val = max(1, min(8, int(val)))
        setattr(ctx.config, key, val)
    ctx.save_config()
    if need_refresh:
        ctx.refresh_env()
    return {"config": asdict(ctx.config), "env": _env_summary()}


@app.post("/api/settings/refresh_env")
def api_refresh_env() -> dict[str, Any]:
    ctx.refresh_env()
    return {"env": _env_summary(), "codecs": codec_capabilities(ctx.env)["codecs"]}


@app.post("/api/presets/custom")
def api_add_custom_preset(req: CustomPresetReq) -> dict[str, Any]:
    name = (req.name or "").strip()[:CUSTOM_PRESET_NAME_MAX]
    if not name:
        raise HTTPException(status_code=400, detail="预设名称不能为空")
    taken = used_preset_names(ctx.config.custom_presets)
    if name in taken:
        raise HTTPException(status_code=400, detail=f"预设名称「{name}」已存在")
    pid = f"cp_{uuid.uuid4().hex[:8]}"
    record = build_custom_preset(name, req.video.to_settings(), pid)
    ctx.config.custom_presets.append(record)
    ctx.save_config()
    return {"preset": record, "summary": preset_summary(req.video.to_settings())}


@app.put("/api/presets/custom/{preset_id}")
def api_update_custom_preset(preset_id: str, req: CustomPresetReq) -> dict[str, Any]:
    raw_id = preset_id.removeprefix("custom:")
    for item in ctx.config.custom_presets:
        if item.get("id") == raw_id:
            name = (req.name or "").strip()[:CUSTOM_PRESET_NAME_MAX]
            if name and name != item.get("name"):
                others = [x for x in ctx.config.custom_presets if x.get("id") != raw_id]
                if name in used_preset_names(others):
                    raise HTTPException(status_code=400, detail=f"预设名称「{name}」已存在")
                item["name"] = name
            item["video"] = settings_to_dict(req.video.to_settings())
            ctx.save_config()
            return {"preset": item}
    raise HTTPException(status_code=404, detail="找不到该自定义预设")


@app.delete("/api/presets/custom/{preset_id}")
def api_delete_custom_preset(preset_id: str) -> dict[str, Any]:
    raw_id = preset_id.removeprefix("custom:")
    before = len(ctx.config.custom_presets)
    ctx.config.custom_presets = [
        x for x in ctx.config.custom_presets if x.get("id") != raw_id
    ]
    if len(ctx.config.custom_presets) == before:
        raise HTTPException(status_code=404, detail="找不到该自定义预设")
    ctx.save_config()
    return {"ok": True}


@app.get("/api/presets/export")
def api_export_presets():
    payload = export_presets_payload(ctx.config.custom_presets)
    return JSONResponse(
        content=payload,
        headers={"Content-Disposition": 'attachment; filename="xiaowan-presets.json"'},
    )


@app.post("/api/presets/import")
def api_import_presets(req: ImportPresetsReq) -> dict[str, Any]:
    merged, errors, imported = import_presets_payload(req.payload, ctx.config.custom_presets)
    ctx.config.custom_presets = merged
    ctx.save_config()
    return {"imported": imported, "errors": errors}


# --------------------------------------------------------------------------- #
# WebSocket 实时通道
# --------------------------------------------------------------------------- #

@app.websocket("/ws")
async def ws_endpoint(ws: WebSocket) -> None:
    await ws.accept()
    hub.clients.add(ws)
    try:
        await ws.send_text(json.dumps({
            "type": "snapshot",
            "env": _env_summary(),
            "queue": _queue_summary(),
        }, ensure_ascii=False))
        while True:
            # 保持连接，忽略客户端心跳文本
            await ws.receive_text()
    except WebSocketDisconnect:
        pass
    finally:
        hub.clients.discard(ws)


# --------------------------------------------------------------------------- #
# 静态前端托管（单容器一体）
# --------------------------------------------------------------------------- #

if STATIC_DIR.is_dir():
    app.mount("/", StaticFiles(directory=str(STATIC_DIR), html=True), name="static")
