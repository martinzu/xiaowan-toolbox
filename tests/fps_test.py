#!/usr/bin/env python3
"""验证帧率选项、精确分数以及真实输出的帧率。"""

from __future__ import annotations

import subprocess
import sys
import tempfile
from fractions import Fraction
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from app.core.commands import build_compress_steps  # noqa: E402
from app.core.ffmpeg import FFmpegEnv  # noqa: E402
from app.core.presets import (FPS_CUSTOM_LABEL, FPS_OPTIONS,  # noqa: E402
                              VideoSettings)

PASS, FAIL = [], []


def check(name: str, ok: bool, detail: str = "") -> None:
    (PASS if ok else FAIL).append(name)
    print(f"  {'✔' if ok else '✘'} {name}" + (f" —— {detail}" if detail else ""))


def main() -> int:
    print("[1] 档位完整性：原版 9 项都要有")
    values = [v for v, _ in FPS_OPTIONS]
    check("第一项是「保持原始」（空字符串）", values[0] == "", repr(values[0]))
    for need, label in (("24000/1001", "23.976"), ("24", "24"), ("25", "25"),
                        ("30000/1001", "29.970"), ("30", "30"), ("50", "50"),
                        ("60000/1001", "59.940"), ("60", "60")):
        check(f"有 {label} fps", need in values, str(values))
    check(f"共 9 项（8 档 + 保持原始）", len(FPS_OPTIONS) == 9, str(len(FPS_OPTIONS)))
    check("自定义标签存在", bool(FPS_CUSTOM_LABEL), FPS_CUSTOM_LABEL)

    print("\n[2] 非整数帧率必须是精确分数（不是小数）")
    for value, label in FPS_OPTIONS:
        if "." in label and "fps" in label:
            check(f"{label} 用分数写法", "/" in value, f"value={value!r}")

    print("\n[3] 按数值升序排列（用户能按顺序找）")
    asc = [Fraction(value) for value in values if value]
    check("递增", asc == sorted(asc), str([round(x, 3) for x in asc]))

    print("\n[4] 命令构造：fps 字符串原样进滤镜，空串不产生滤镜")
    env = FFmpegEnv().refresh()
    for value, label in (("", "保持原始"), ("24000/1001", "23.976"),
                         ("25", "25"), ("60000/1001", "59.94")):
        s = VideoSettings(fps=value)
        args = build_compress_steps(env, Path("a.mp4"), Path("b.mp4"), s)[0].args
        fps_args = [a for a in args if str(a).startswith("fps=")]
        if value == "":
            check(f"{label} 不产生 fps 滤镜", fps_args == [], str(fps_args))
        else:
            # 🔴 必须是原样的字符串，不能被 float 化再格式化
            check(f"{label} 原样传入", fps_args == [f"fps={value}"], str(fps_args))

    print("\n[5] 实际编码：输出帧率必须是标准值")
    if not (env.ready and env.has_probe):
        print(env.startup_error or "真实帧率验证需要 FFmpeg 和 ffprobe")
        return 2
    work = Path(tempfile.mkdtemp(prefix="fps_test_"))
    src = work / "src.mp4"
    subprocess.run([env.ffmpeg, "-hide_banner", "-loglevel", "error",
                    "-f", "lavfi", "-i", "testsrc2=s=320x180:r=30", "-t", "2",
                    "-c:v", "libx264", "-pix_fmt", "yuv420p", str(src)],
                   check=True, capture_output=True)
    for value, want in (("24000/1001", "24000/1001"),
                        ("30000/1001", "30000/1001"),
                        ("60000/1001", "60000/1001"),
                        ("25", "25/1")):
        out = work / f"o{value.replace('/', '_')}.mp4"
        s = VideoSettings(fps=value)
        args = build_compress_steps(env, src, out, s)[0].args
        r = subprocess.run(args, capture_output=True)
        if r.returncode != 0:
            check(f"{value} 编码成功", False, "rc!=0")
            continue
        got = subprocess.run(
            [env.ffprobe, "-v", "error", "-select_streams", "v:0",
             "-show_entries", "stream=r_frame_rate", "-of", "csv=p=0", str(out)],
            capture_output=True).stdout.decode("utf-8", "replace").strip()
        check(f"{value} → 输出 {want}", got == want, got)

    print("\n" + "=" * 56)
    print(f"通过 {len(PASS)} 项，失败 {len(FAIL)} 项")
    for n in FAIL:
        print(f"  失败：{n}")
    return 0 if not FAIL else 1


if __name__ == "__main__":
    raise SystemExit(main())
