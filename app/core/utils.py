"""通用工具：体积/时长格式化、路径处理、平台目录。"""

from __future__ import annotations

import os
import re
import sys
from pathlib import Path

APP_NAME = "XiaoWanToolbox"

VIDEO_EXTS = {
    ".mp4", ".mkv", ".mov", ".avi", ".flv", ".wmv", ".webm", ".m4v",
    ".mpg", ".mpeg", ".ts", ".m2ts", ".vob", ".rmvb", ".3gp", ".ogv",
}
AUDIO_EXTS = {
    ".mp3", ".aac", ".m4a", ".flac", ".wav", ".ape", ".ogg", ".opus",
    ".wma", ".alac", ".aiff", ".ac3", ".dts", ".amr",
}
SUB_EXTS = {".srt", ".ass", ".ssa", ".sub", ".vtt"}

#: 封面图扩展名。🔴 用**列表**而不是 set —— 顺序就是优先级。
#: 同名图片可能有好几张（课时2.jpg + 课时2.png），封面只能选一张，
#: 必须有确定的"第一个"。字幕用 set 是因为它**全都要嵌**，顺序无所谓。
#: jpg 排第一：它是资源管理器/播放器兼容性最好的格式（实测 foobar2000
#: 写进 MP4 covr 原子里的就是 JPEG，格式码 0x0D）。
COVER_EXTS = [".jpg", ".jpeg", ".png", ".webp"]


def is_macos() -> bool:
    return sys.platform == "darwin"


def is_windows() -> bool:
    return sys.platform.startswith("win")


def ffmpeg_install_hint() -> str:
    """按平台给出安装 / 指定 ffmpeg 的提示。"""
    if is_macos():
        return "brew install ffmpeg"
    if is_windows():
        return "安装 ffmpeg 并加入 PATH，或在功能设置中指定可执行文件"
    return "用包管理器安装，例如 sudo apt install ffmpeg"


def human_size(num: float | int | None) -> str:
    """1536 -> '1.50 KB'"""
    if num is None:
        return "—"
    try:
        num = float(num)
    except (TypeError, ValueError):
        return "—"
    if num < 0:
        return "—"
    units = ["B", "KB", "MB", "GB", "TB"]
    idx = 0
    while num >= 1024 and idx < len(units) - 1:
        num /= 1024.0
        idx += 1
    if idx == 0:
        return f"{int(num)} B"
    return f"{num:.2f} {units[idx]}"


def human_duration(seconds: float | None) -> str:
    """3725 -> '01:02:05'"""
    if seconds is None or seconds < 0:
        return "—"
    seconds = int(round(seconds))
    h, rem = divmod(seconds, 3600)
    m, s = divmod(rem, 60)
    if h:
        return f"{h:02d}:{m:02d}:{s:02d}"
    return f"{m:02d}:{s:02d}"


def human_bitrate(bps: float | None) -> str:
    if not bps or bps <= 0:
        return "—"
    if bps >= 1_000_000:
        return f"{bps / 1_000_000:.2f} Mbps"
    return f"{bps / 1000:.0f} kbps"


def parse_bitrate(text: str | int | None) -> int:
    """'128k' / '2M' / 128000 -> bps"""
    if text is None:
        return 0
    if isinstance(text, int):
        return text
    t = str(text).strip().lower()
    try:
        if t.endswith("k"):
            return int(float(t[:-1]) * 1000)
        if t.endswith("m"):
            return int(float(t[:-1]) * 1_000_000)
        return int(float(t))
    except ValueError:
        return 0


def data_dir() -> Path:
    """平台标准配置目录。支持 XIAOWAN_CONFIG_DIR 覆盖（Docker 挂载 /config 时使用）。"""
    env_dir = os.environ.get("XIAOWAN_CONFIG_DIR", "").strip()
    if env_dir:
        base = Path(env_dir)
    elif is_macos():
        base = Path.home() / "Library" / "Application Support" / APP_NAME
    elif is_windows():
        base = Path(os.environ.get("APPDATA", Path.home())) / APP_NAME
    else:
        base = Path(os.environ.get("XDG_CONFIG_HOME", Path.home() / ".config")) / APP_NAME
    base.mkdir(parents=True, exist_ok=True)
    return base


def media_root_dir() -> Path:
    """NAS / Docker 媒体挂载根目录。

    优先读环境变量 XIAOWAN_MEDIA_DIR；若未设置且 /media 存在则用 /media；
    否则回退到当前用户目录（方便本机源码直接调试）。
    """
    env_dir = os.environ.get("XIAOWAN_MEDIA_DIR", "").strip()
    if env_dir:
        return Path(env_dir).resolve()
    docker_media = Path("/media")
    if docker_media.is_dir():
        return docker_media.resolve()
    return Path.home().resolve()


def is_path_within(path: Path, root: Path) -> bool:
    """判断 path 是否落在 root 目录树内（防路径穿越）。"""
    try:
        path.resolve().relative_to(root.resolve())
        return True
    except ValueError:
        return False


def resolve_safe_path(raw: str, extra_roots: list[Path] | None = None) -> Path:
    """把前端传来的路径解析为合法的宿主机/容器内路径，防止越权访问。"""
    if not raw:
        raise ValueError("路径不能为空")
    p = Path(raw)
    root = media_root_dir()
    if not p.is_absolute():
        p = root / p
    resolved = p.resolve()
    if os.environ.get("XIAOWAN_ALLOW_ANY_PATH") == "1":
        return resolved
    allowed = [root] + [r.resolve() for r in (extra_roots or []) if r]
    if any(is_path_within(resolved, base) for base in allowed):
        return resolved
    raise PermissionError(f"路径不在允许访问的挂载目录内：{raw}")


def config_path() -> Path:
    return data_dir() / "config.json"


def unique_path(path: Path, reserved: set[Path] | None = None) -> Path:
    """跳过已有文件和队列占用的路径，按需追加序号。"""
    def available(candidate: Path) -> bool:
        return not candidate.exists() and (not reserved or candidate.resolve() not in reserved)

    if available(path):
        return path
    stem, suffix, parent = path.stem, path.suffix, path.parent
    idx = 1
    while True:
        cand = parent / f"{stem}_{idx}{suffix}"
        if available(cand):
            return cand
        idx += 1


def collect_media_files(paths: list[str], exts: set[str], recursive: bool = False) -> list[Path]:
    """展开目录、按扩展名过滤、去重并保持顺序。"""
    result: list[Path] = []
    seen: set[str] = set()

    def _add(p: Path) -> None:
        key = str(p.resolve()).lower()
        if key in seen:
            return
        seen.add(key)
        result.append(p)

    for raw in paths:
        p = Path(raw)
        if p.is_dir():
            it = p.rglob("*") if recursive else p.glob("*")
            for child in sorted(it):
                if child.is_file() and child.suffix.lower() in exts:
                    _add(child)
        elif p.is_file():
            _add(p)
    return result


def safe_stem(path: Path) -> str:
    """去掉文件名里对 ffmpeg 不友好的字符。"""
    bad = '<>:"/\\|?*\n\r\t'
    name = "".join("_" if c in bad else c for c in path.stem).strip()
    return name or "output"


# --------------------------------------------------------------------------- #
# 文件名清洗（Jellyfin / TRaSH 规范）
# --------------------------------------------------------------------------- #

#: 站点/发布组方括号标记：`[EZTVx.to]`、`[rarbg]`、`[TGx]`、`【字幕组】`
_BRACKET_TAG = re.compile(r"[\[【(（][^\]】)）]{0,40}[\]】)）]")

#: 尾部发布组：`-poke`、`-NTb`、`-FLUX`、`-RARBG`
_RELEASE_GROUP = re.compile(r"-[A-Za-z0-9]{2,20}$")
_DASHED_EPISODE_END = re.compile(
    r"(?<![a-z0-9])s[0-9]+(?:[ ._-]*e[0-9]+)*[ ._]*-e[0-9]+$",
    re.IGNORECASE | re.ASCII,
)

#: 常见画质/编码标记，Jellyfin 靠它们刮削，必须保留
_KEEP_TOKENS = {
    "2160p", "1080p", "1080i", "720p", "576p", "480p",
    "web", "webrip", "web-dl", "webdl", "bluray", "blu-ray", "bdrip",
    "hdtv", "dvdrip", "remux", "hdr", "hdr10", "dv", "dolby", "vision",
    "x264", "x265", "h264", "h265", "hevc", "avc", "av1", "10bit", "8bit",
    "aac", "ac3", "eac3", "dts", "truehd", "flac", "atmos", "ddp", "dd",
    "proper", "repack", "extended", "uncut", "imax", "complete",
}


def clean_release_stem(stem: str) -> str:
    """按 Jellyfin 命名规范清洗发布名。

    只做「删噪声」，不动剧集结构 —— `SxxExx`、分辨率、编码、音轨标记
    全部原样保留，否则 Jellyfin / Emby 会刮削失败。

    处理顺序（顺序有讲究）：
      1. 去掉方括号站点标记（`[EZTVx.to]`）—— 必须先做，否则里面的
         点号会被后面的分隔符折叠规则搅乱
      2. 去掉尾部 `-GROUP`
      3. 折叠多余分隔符：`..` → `.`、`--` → `-`、`._` → `.`
      4. 去掉首尾多余的点/横线/空格

    例：
      `mobland.s02e01.1080p.web.h264-poke[EZTVx.to]`
        → `mobland.s02e01.1080p.web.h264`
    """
    text = (stem or "").strip()
    if not text:
        return stem

    # 1. 方括号标记。整段是画质/编码标记时保留（如 `[1080p]`），否则删掉。
    def _drop_bracket(m: re.Match[str]) -> str:
        inner = m.group(0)[1:-1].strip().lower()
        if inner in _KEEP_TOKENS:
            return m.group(0)
        return ""

    text = _BRACKET_TAG.sub(_drop_bracket, text)

    # 2. 去掉尾部发布组，保留 S02-E01 这样的季集号。
    if not _DASHED_EPISODE_END.search(text):
        stripped = _RELEASE_GROUP.sub("", text)
        if stripped.strip(" .-_"):
            text = stripped

    # 3. 折叠分隔符
    text = re.sub(r"\.{2,}", ".", text)
    text = re.sub(r"-{2,}", "-", text)
    text = re.sub(r"\.{1,}(?=[-_.])|(?<=[-_.])\.{1,}", ".", text)
    text = re.sub(r"[\s_]{2,}", " ", text)

    # 4. 收尾
    text = text.strip(" .-_")
    return text or stem
