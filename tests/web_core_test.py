#!/usr/bin/env python3
"""Web 改造核心层无 Qt 依赖与 NAS 安全目录测试。"""

from __future__ import annotations

import json
import os
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

# 强制隔离配置与媒体根目录到临时目录
TMP = Path(tempfile.mkdtemp(prefix="xiaowan_web_core_"))
CFG_DIR = TMP / "config"
MEDIA_DIR = TMP / "media"
OUTSIDE_DIR = TMP / "secret"
CFG_DIR.mkdir()
MEDIA_DIR.mkdir()
OUTSIDE_DIR.mkdir()
(MEDIA_DIR / "movies").mkdir()
(MEDIA_DIR / "movies" / "demo.mp4").write_bytes(b"fake-video")
(MEDIA_DIR / "movies" / "demo.jpg").write_bytes(b"fake-cover")
(OUTSIDE_DIR / "private.txt").write_text("no access", encoding="utf-8")

os.environ["XIAOWAN_CONFIG_DIR"] = str(CFG_DIR)
os.environ["XIAOWAN_MEDIA_DIR"] = str(MEDIA_DIR)

# 禁止导入 PySide6，验证 core + context 完全去 Qt 化
sys.modules["PySide6"] = None  # type: ignore[assignment]
sys.modules["PySide6.QtCore"] = None  # type: ignore[assignment]

from app.context import AppContext  # noqa: E402
from app.core.events import Signal  # noqa: E402
from app.core.ffmpeg import MediaInfo, StreamInfo  # noqa: E402
from app.core.services import (  # noqa: E402
    USE_CASES,
    audio_compat_warning,
    browse_directory,
    build_info_text,
    codec_capabilities,
    format_media_info_payload,
    task_to_dict,
)
from app.core.task import Task, TaskKind  # noqa: E402
from app.core.utils import config_path, media_root_dir, resolve_safe_path  # noqa: E402

PASS, FAIL = [], []


def check(name: str, ok: bool, detail: str = "") -> None:
    (PASS if ok else FAIL).append(name)
    print(f"  {'✔' if ok else '✘'} {name}" + (f" —— {detail}" if detail else ""))


def main() -> int:
    print("[1] Signal 与 AppContext 无 Qt 导入验证")
    sig = Signal()
    received = []
    cb = lambda x: received.append(x)
    sig.connect(cb)
    sig.emit("hello")
    sig.disconnect(cb)
    sig.emit("world")
    check("Signal 收发与解绑正常", received == ["hello"], str(received))

    ctx = AppContext()
    cfg_hits = []
    ctx.configChanged.connect(lambda: cfg_hits.append(1))
    ctx.save_config()
    check("AppContext 初始化成功且配置落盘", config_path().exists(), str(config_path()))
    check("configChanged 信号触发", len(cfg_hits) == 1)

    config_path().write_text(json.dumps({
        "theme": "dark",
        "concurrency": 3,
        "custom_presets": [{"id": "cp_legacy", "name": "NAS", "video": {}}],
        "window_geometry": "legacy",
        "open_when_done": True,
    }), encoding="utf-8")
    old_config = AppContext().config
    check("旧配置的 Web 设置和预设仍可读",
          old_config.theme == "dark" and old_config.concurrency == 3
          and old_config.custom_presets[0]["id"] == "cp_legacy")
    old_config.save()
    saved = json.loads(config_path().read_text(encoding="utf-8"))
    check("保存时移除废弃的桌面字段",
          "window_geometry" not in saved and "open_when_done" not in saved)

    print("\n[2] NAS 路径安全与目录浏览")
    check("media_root_dir 指向 XIAOWAN_MEDIA_DIR", media_root_dir() == MEDIA_DIR.resolve())
    listing = browse_directory("", kind="video")
    check("根目录列出子文件夹 movies", any(d["name"] == "movies" for d in listing["dirs"]))
    sub = browse_directory(str(MEDIA_DIR / "movies"), kind="video")
    check("子目录按 video 过滤掉 jpg", [f["name"] for f in sub["files"]] == ["demo.mp4"])

    blocked = False
    try:
        resolve_safe_path(str(OUTSIDE_DIR / "private.txt"))
    except PermissionError:
        blocked = True
    check("越权路径被 PermissionError 拦截", blocked)

    traversal = False
    try:
        resolve_safe_path("../secret/private.txt")
    except PermissionError:
        traversal = True
    check("路径穿越 ../ 被拦截", traversal)

    print("\n[3] 业务辅助逻辑")
    check("USE_CASES 两档齐全", len(USE_CASES) == 2)
    fake_info = MediaInfo(
        path=MEDIA_DIR / "movies" / "demo.mp4",
        duration=125.5,
        size=10_485_760,
        format_name="mov,mp4,m4a",
        format_long_name="QuickTime / MOV",
        bit_rate=668_000,
        video=StreamInfo(index=0, codec_type="video", codec_name="h264", width=1920, height=1080, fps=24.0),
        audios=[StreamInfo(index=1, codec_type="audio", codec_name="ac3", channels=6, channel_layout="5.1", sample_rate=48000)],
    )
    warn = audio_compat_warning("mp4", "copy", fake_info)
    check("MP4 复制 AC3 音轨触发兼容警告", "AC3" in warn, warn)
    payload = format_media_info_payload(fake_info)
    check("媒体信息payload结构完整", payload["ok"] and payload["video"]["resolution"] == "1920×1080")
    txt = build_info_text(fake_info)
    check("媒体信息纯文本导出包含分辨率与音轨", "1920×1080" in txt and "AC3" in txt)

    t = Task(kind=TaskKind.COMPRESS, src=fake_info.path, dst=MEDIA_DIR / "movies" / "out.mp4")
    td = task_to_dict(t)
    check("task_to_dict 序列化正常", td["id"] == t.id and td["kind"] == "compress")

    caps = codec_capabilities(None)
    check("codec_capabilities 返回编码器列表", len(caps["codecs"]) >= 5)

    print("\n[4] Intel Linux VAAPI / QSV 命令构造")
    from app.core.commands import _quality_args, _speed_args, build_compress_steps
    from app.core.ffmpeg import FFmpegEnv, _hw_probe_cmd
    from app.core.presets import VideoSettings, _HW_TABLE, HW_H264, HW_H265, HW_AV1

    check("Linux 候选含 QSV 与 VAAPI", "h264_qsv" in _HW_TABLE[HW_H264]["linux"] and "h264_vaapi" in _HW_TABLE[HW_H264]["linux"])
    check("Linux HEVC/AV1 含 QSV 与 VAAPI", "hevc_qsv" in _HW_TABLE[HW_H265]["linux"] and "av1_qsv" in _HW_TABLE[HW_AV1]["linux"])
    check("VAAPI 质量参数走 -rc_mode CQP -qp", _quality_args("h264_vaapi", 23) == ["-rc_mode", "CQP", "-qp", "23"])
    check("VAAPI 不传 -preset", _speed_args("h264_vaapi", "medium") == [])

    os.environ["XIAOWAN_VAAPI_DEVICE"] = "/dev/dri/renderD128"
    va_steps = build_compress_steps(
        FFmpegEnv(), fake_info.path, MEDIA_DIR / "movies" / "va.mp4",
        VideoSettings(codec="h264_vaapi", crf=22, preset="medium"), fake_info,
    )
    va_cmd = " ".join(va_steps[0].args)
    check("VAAPI 命令含 -vaapi_device 与 hwupload", "-vaapi_device /dev/dri/renderD128" in va_cmd and "hwupload" in va_cmd and "-preset" not in va_cmd, va_cmd)
    pcmd, perr = _hw_probe_cmd("ffmpeg", "hevc_vaapi", ["-pix_fmt", "yuv420p10le"])
    check("VAAPI 10bit 试编自动转 format=p010,hwupload", perr is None and "format=p010,hwupload" in pcmd)

    print(f"\n通过 {len(PASS)} 项，失败 {len(FAIL)} 项")
    return 0 if not FAIL else 1


if __name__ == "__main__":
    raise SystemExit(main())
