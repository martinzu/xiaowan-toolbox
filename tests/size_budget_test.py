#!/usr/bin/env python3
"""目标体积预算、编码命令和试压片段的核心回归。"""

from __future__ import annotations

import os
import sys
import tempfile
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from app.context import AppContext  # noqa: E402


PASS, FAIL = [], []


def check(name: str, ok: bool, detail: str = "") -> None:
    (PASS if ok else FAIL).append(name)
    print(("  ✔ " if ok else "  ✘ ") + name + (" —— " + detail if detail else ""))


def test_av1_twopass_unit() -> None:
    """AV1 目标体积的命令构造（不开引擎）。

    回归两件事：AV1 必须和 x264/x265 一样走两遍 ABR（旧的 capped CRF
    受 mbr 瞬时上限所限，实测只用掉 76% 预算）；色深必须真传下去。
    """
    from app.core.size_budget import solve
    from app.core.size_service import build_size_steps
    from app.core.ffmpeg import MediaInfo, StreamInfo
    from app.core.presets import Container, VideoSettings

    ctx = AppContext()
    env = ctx.env
    m = MediaInfo(path=Path("x.mp4"), duration=60, size=2 * 1024 ** 3,
                  video=StreamInfo(index=0, codec_type="video", codec_name="h264",
                                   width=1920, height=1080, fps=30))
    st = VideoSettings(codec="libsvtav1", preset="veryfast", container=Container.MKV,
                       pix_fmt="yuv420p10le")
    budget = solve(m, 2.0, "mkv", audio_mode="aac", audio_kbps=128)
    work = Path(tempfile.gettempdir()) / "xiaowan_av1_cmd_probe"
    steps = build_size_steps(env, Path("x.mp4"), Path("o.mkv"), st, budget, work,
                             audio_mode="aac", info=m)
    arg_list = [" ".join(str(a) for a in s.args) for s in steps]
    joined = " ".join(arg_list)

    print("\n[AV1 目标体积命令构造]")
    check("两步（两遍 ABR）", len(steps) == 2, f"{len(steps)} 步")
    check("第一遍是 -pass 1", "-pass 1" in arg_list[0])
    check("第二遍是 -pass 2", "-pass 2" in arg_list[1])
    check("用 -b:v 预算码率", f"-b:v {budget.video_kbps}k" in joined,
          f"{budget.video_kbps} kbps")
    check("不再出现 CRF / mbr", "-crf" not in joined and "mbr" not in joined)
    check("色深 10bit 真传下去了", "-pix_fmt yuv420p10le" in joined)
    check("SVT-AV1 不传 -maxrate（本机该构建会报错）", "-maxrate" not in joined)
    check("速度档翻成 SVT 数字档", "-preset 9" in joined, "veryfast → 9")


def test_fill_helpers_unit() -> None:
    """「尽量用满」的三个纯逻辑函数（不开引擎）。

    守三件事：
      1. 欠标判定的触发线（低于目标 5%）；
      2. 「加码率没涨」的判据（涨幅 <5% 停手，否则纯色素材会死循环）；
      3. 码率外推在震荡数据上要**收敛**——线性外推在短视频上会在两点间
         来回跳（实测 3183→3543→3214），有历史观测时必须走对数插值。
    """
    from app.core.size_budget import (FILL_TRIGGER, SizeBudget, correct_kbps,
                                      fill_hopeless, needs_fill)

    b = SizeBudget(target_bytes=1000 * 1024, duration=3.0, container="mkv",
                   audio_kbps=0, audio_streams=0, video_kbps=100,
                   overhead_fixed=0, overhead_ratio=0.0)
    target = b.target_bytes

    print("\n[「尽量用满」的三个判据]")
    check("没勾选时永不补跑",
          not needs_fill(b, int(target * 0.3), False))
    check("勾选且明显欠标 → 补跑",
          needs_fill(b, int(target * 0.5), True))
    check(f"只差 {FILL_TRIGGER*100:.0f}% 以内不补（不值得多跑一轮）",
          not needs_fill(b, int(target * 0.97), True),
          f"{0.97:.0%} > {1-FILL_TRIGGER:.0%}")
    check("刚好在触发线下 → 补跑",
          needs_fill(b, int(target * (1 - FILL_TRIGGER) - 1), True))

    check("纯色素材（体积不涨）判为撑不满", fill_hopeless(b, 5000, 5050))
    check("正常增长不判撑不满", not fill_hopeless(b, 5000, 9000))
    check("首轮没有基线时不判撑不满", not fill_hopeless(b, 0, 5000))

    # 实测数据：3183k→86%、3526k→105%，线性外推会来回震荡
    hist = [(2676, int(target * 0.70)), (3650, int(target * 1.10))]
    lin = correct_kbps(b, 3183, int(target * 0.86))
    interp = correct_kbps(b, 3183, int(target * 0.86), hist)
    print(f"      3183k@86%：线性 {lin}k / 插值 {interp}k")
    check("有历史时不再用线性外推", interp != lin, f"{lin} vs {interp}")
    check("插值落在两个观测点之间", 2676 < interp < 3650, str(interp))
    check("插值结果贴近 3400（实测收敛值）", abs(interp - 3400) < 200, str(interp))

    # 没有跨越目标的观测对时，退回线性外推（不能瞎插值）
    only_low = [(2676, int(target * 0.70))]
    check("只有欠标观测时退回线性外推",
          correct_kbps(b, 3183, int(target * 0.86), only_low) == lin)

    # 欠标提示的阈值：明显欠标（>15%）才提醒，普通素材（96~98%）别打扰
    from app.core.engine import FILL_HINT_GAP
    check("欠标提示阈值是 15%", abs(FILL_HINT_GAP - 0.15) < 1e-9, str(FILL_HINT_GAP))
    check("96% 不触发提示", 0.96 >= 1 - FILL_HINT_GAP)
    check("41% 会触发提示", 0.41 < 1 - FILL_HINT_GAP)


def test_cqp_unit() -> None:
    """硬件编码的固定 QP 路径（不开引擎）。

    守的是 P0 那个 bug：硬件编码器不产生 passlog（实测 pass1 日志 0 字节），
    两遍 ABR 名存实亡、体积超 1.2~2.4 倍。所以这类编码器必须走 CQP。
    """
    from app.core.commands import can_cqp, cqp_args
    from app.core.ffmpeg import MediaInfo, StreamInfo
    from app.core.presets import Container, VideoSettings
    from app.core.size_budget import solve
    from app.core.size_service import (build_cqp_correction_steps,
                                       build_cqp_steps, build_size_task)

    print("\n[硬件编码的 CQP 路径]")
    check("AMF / NVENC 支持 CQP",
          all(can_cqp(c) for c in ("h264_amf", "hevc_amf",
                                   "h264_nvenc", "hevc_nvenc")))
    check("QSV 不支持纯 CQP（只有 min/max_qp）", not can_cqp("h264_qsv"))
    check("VideoToolbox 不支持（只有 qscale）", not can_cqp("h264_videotoolbox"))
    check("软编不需要 CQP", not can_cqp("libx264"))

    check("AMF 的写法是 -rc cqp -qp_i/-qp_p",
          cqp_args("h264_amf", 35) == ["-rc", "cqp", "-qp_i", "35", "-qp_p", "35"],
          str(cqp_args("h264_amf", 35)))
    check("NVENC 的写法是 -rc constqp -qp",
          cqp_args("h264_nvenc", 30) == ["-rc", "constqp", "-qp", "30"],
          str(cqp_args("h264_nvenc", 30)))
    check("QP 会被钳在 0~51", cqp_args("h264_amf", 99)[3] == "51",
          str(cqp_args("h264_amf", 99)))

    ctx = AppContext()
    m = MediaInfo(path=Path("x.mp4"), duration=60, size=2 * 1024 ** 3,
                  video=StreamInfo(index=0, codec_type="video", codec_name="h264",
                                   width=1920, height=1080, fps=30))
    budget = solve(m, 2.0, "mkv", audio_mode="aac", audio_kbps=128)
    st = VideoSettings(codec="h264_amf", preset="medium", container=Container.MKV)

    steps = build_cqp_steps(ctx.env, Path("x.mp4"), Path("o.mkv"), st, budget, 30,
                            audio_mode="aac", info=m)
    joined = " ".join(" ".join(str(a) for a in s.args) for s in steps)
    check("CQP 只有一步（单遍）", len(steps) == 1, f"{len(steps)} 步")
    check("CQP 命令里没有 -pass / passlog",
          "-pass" not in joined and "passlogfile" not in joined)
    check("CQP 命令里没有 -b:v（码率不参与）", "-b:v" not in joined)

    # 超标 → QP 必须**上升**（体积变小）；方向错了会越修越大
    over = int(budget.target_bytes * 1.8)
    s2, qp2 = build_cqp_correction_steps(ctx.env, Path("x.mp4"), Path("o.mkv"),
                                         st, budget, 30, over,
                                         audio_mode="aac", info=m)
    check("超标时 QP 上升（体积变小）", qp2 > 30, f"30 → {qp2}")
    under = int(budget.target_bytes * 0.5)
    s3, qp3 = build_cqp_correction_steps(ctx.env, Path("x.mp4"), Path("o.mkv"),
                                         st, budget, 30, under,
                                         audio_mode="aac", info=m)
    check("欠标时 QP 下降（体积变大）", qp3 < 30, f"30 → {qp3}")

    # 任务装配：硬件编码必须走 CQP，而不是两遍 ABR
    task = build_size_task(ctx, Path("x.mp4"), m, st, 2.0, audio_mode="aac")
    check("任务被识别为 CQP 模式", task.qp_used >= 0, f"qp_used={task.qp_used}")
    check("CQP 任务只有一步", len(task.steps) == 1, f"{len(task.steps)} 步")
    check("CQP 任务没有两遍分析",
          all("-pass" not in " ".join(str(a) for a in s.args) for s in task.steps))

    # 不可 CQP 的硬件编码必须被拒绝，而不是给出一个注定不准的承诺
    qsv = VideoSettings(codec="h264_qsv", preset="medium", container=Container.MKV)
    tq = build_size_task(ctx, Path("x.mp4"), m, qsv, 2.0, audio_mode="aac")
    check("QSV 目标体积被拒绝", not tq.steps, f"{len(tq.steps)} 步")
    check("拒绝原因说得清", "固定 QP" in (tq.message or ""), tq.message)


def test_vbv_guard_unit() -> None:
    """两遍 ABR 必须带 VBV（maxrate + bufsize 齐全）。

    实测（140 Mbps 噪声 3s，目标 250k）：
      * 只 `-b:v`、无 VBV        → **107.6 倍**（QP 被打到 1~2，几乎无损）
      * 只加 `-maxrate`、无 bufsize → **107.6 倍**（VBV 不生效！）
      * 两者齐全                  → 0.6 倍 ✔
    这条守的是「别为了省事把 VBV 去掉，也别只留 maxrate」。
    """
    from app.core.presets import Container, VideoSettings
    from app.core.size_service import _video_args

    print("\n[两遍 ABR 的 VBV 守卫]")
    st = VideoSettings(codec="libx264", preset="medium", container=Container.MKV)
    args = _video_args("libx264", st, 1000)
    check("带 -maxrate", "-maxrate" in args, str(args[:8]))
    check("带 -bufsize", "-bufsize" in args)
    # 只给 maxrate 等于没给 —— 这是实测确认的坑，必须两者齐全
    check("maxrate 与 bufsize 同时存在",
          "-maxrate" in args and "-bufsize" in args)
    mr = int(args[args.index("-maxrate") + 1].rstrip("k"))
    bs = int(args[args.index("-bufsize") + 1].rstrip("k"))
    check("maxrate 约为码率的 1.4 倍", 1.3 <= mr / 1000 <= 1.5, f"{mr} vs 1000")
    check("bufsize 约为码率的 2.8 倍", 2.5 <= bs / 1000 <= 3.0, f"{bs} vs 1000")
    # 缓冲不能太大：实测 10×码率 → 1.9 倍、20× → 3.2 倍（越攒越漏）
    check("bufsize 没有大到 10 倍码率（实测会漏到 1.9 倍）", bs / 1000 < 5.0,
          f"{bs / 1000:.1f}x")

    # AV1 的例外：该构建不吃 maxrate，跳过是**有意**的，别当 bug 修
    av1 = _video_args("libsvtav1", st, 1000)
    check("libsvtav1 有意跳过 VBV（该构建不吃）",
          "-maxrate" not in av1, str(av1[:6]))


def test_fill_policy_unit() -> None:
    """「尽量用满」的默认值与快速单遍的互斥关系（用户 2026-11-11 拍板）。

    两个决定：
      1. 默认勾上 —— 用户要的是"按文件大小"，用满是自然期待；不需要时它不动
         （低于目标 5% 才触发，普通素材 96~98% 到不了这条线）。
      2. 快速单遍下禁用 —— 该档起手只给 97% 码率，实测常落在 93~94%，
         刚好低于触发线 → 几乎每次都补跑，耗时翻倍只换 3 个百分点。
    """
    from app.core.ffmpeg import MediaInfo, StreamInfo
    from app.core.presets import Container, VideoSettings
    from app.core.size_service import build_size_task

    print("\n[严格与快速单遍模式的目标体积修正]")
    ctx = AppContext()
    m = MediaInfo(path=Path("x.mp4"), duration=60, size=10 ** 8,
                  video=StreamInfo(index=0, codec_type="video",
                                   codec_name="h264", width=1920, height=1080,
                                   fps=30))
    st = VideoSettings(codec="libx264", preset="medium", container=Container.MKV)
    t_fast = build_size_task(ctx, Path("x.mp4"), m, st, 2.0, policy="fast",
                             fill_target=True)
    t_strict = build_size_task(ctx, Path("x.mp4"), m, st, 2.0, policy="strict",
                               fill_target=True)
    check("快速档即使传 True 也不补跑", t_fast.fill_target is False)
    check("严格档尊重 True", t_strict.fill_target is True)
    check("快速档传 False 也是 False",
          build_size_task(ctx, Path("x.mp4"), m, st, 2.0, policy="fast",
                          fill_target=False).fill_target is False)


def test_audio_cost_unit() -> None:
    """音频预算占用必须可见（设计评审待办 2）。

    目标体积模式下音频和视频抢同一块预算。实测 1MB / 12s 目标下
    128k 音频占约 19%，用户完全看不出"画面只剩多少码率"。
    """
    from app.core.ffmpeg import MediaInfo, StreamInfo
    from app.core.size_budget import solve

    print("\n[音频预算占用]")
    m = MediaInfo(path=Path("x.mp4"), duration=12.0, size=10 ** 8,
                  video=StreamInfo(index=0, codec_type="video",
                                   codec_name="h264", width=1920, height=1080,
                                   fps=30),
                  audios=[StreamInfo(index=1, codec_type="audio",
                                     codec_name="aac", channels=2,
                                     bit_rate=192000)])
    b = solve(m, 1.0, "mp4", audio_mode="aac", audio_kbps=128)
    ratio = b.audio_bytes / b.target_bytes * 100
    check("音频占预算比例算得出来（1MB/12s/128k 约 19%）",
          15 < ratio < 25, f"{ratio:.1f}%")
    check("视频预算相应减少",
          b.video_kbps < solve(m, 1.0, "mp4", audio_mode="none").video_kbps,
          f"{b.video_kbps} vs 无音频 {solve(m, 1.0, 'mp4', audio_mode='none').video_kbps}")
    check("移除音轨时音频字节为 0",
          solve(m, 1.0, "mp4", audio_mode="none").audio_bytes == 0)


def test_sample_unit() -> None:
    from app.core.commands import SAMPLE_SECONDS, sample_span, truncated_info
    from app.core.ffmpeg import FFmpegEnv, MediaInfo, StreamInfo

    print("\n[试压范围、预算与命令参数]")
    env = FFmpegEnv()
    def _mi(dur):
        return MediaInfo(path=Path("x.mp4"), duration=dur, size=10 ** 7,
                         video=StreamInfo(index=0, codec_type="video",
                                          codec_name="h264"))

    # 取中间段，不是片头 —— 片头常是黑场/标题，压出来好看但不代表全片
    ss, dur = sample_span(_mi(600))
    check("长片取中间：起点约在正中", abs(ss - 290) < 1, f"ss={ss}")
    check("时长正好 20 秒（不超源）", dur == SAMPLE_SECONDS, f"{dur}")
    check("短片不超源时长", sample_span(_mi(8))[1] == 8.0,
          str(sample_span(_mi(8))))
    check("无时长信息时不截取", sample_span(_mi(0)) == (0.0, 0.0))
    check("first/last 也能取",
          sample_span(_mi(100), position="first")[0] == 0.0
          and abs(sample_span(_mi(100), position="last")[0] - 80) < 1)

    # 🔴 最关键：截断 info —— 预算与进度都按它算
    ti = truncated_info(_mi(600))
    check("截断后的 info 时长 = 样本时长", ti is not None and ti.duration == SAMPLE_SECONDS,
          str(ti.duration if ti else None))
    check("截断不改变其他字段（源信息保留）",
          ti is not None and ti.video is not None and ti.size == 10 ** 7)

    # 预算必须按样本时长算，否则样本体积对不上（照抄参考实现最大的坑）
    from app.core.size_budget import solve
    b_full = solve(_mi(600), 1.0, "mp4", audio_mode="aac", audio_kbps=128)
    b_samp = solve(ti, 1.0, "mp4", audio_mode="aac", audio_kbps=128)
    check("样本预算的码率远高于完整片（按 20s 算而不是 600s）",
          b_samp.video_kbps > b_full.video_kbps * 10,
          f"{b_samp.video_kbps} vs {b_full.video_kbps}")

    # 命令里真的带了 -ss / -t，且 -ss 在 -i 之前（输入侧 seek，才快）
    from app.core.commands import build_compress_steps
    from app.core.presets import Container as _C, VideoSettings as _VS
    _st = _VS(codec="libx264", crf=28, preset="veryfast", container=_C.MP4,
              audio_codec="aac", audio_bitrate_kbps=128)
    _steps = build_compress_steps(env, Path("x.mp4"), Path("o.mp4"),
                                  _st, _mi(600), clip=(290.0, 20.0))
    _args = _steps[0].args
    check("命令带 -ss", "-ss" in _args)
    check("-ss 在 -i 之前（输入侧 seek）",
          _args.index("-ss") < _args.index("-i"))
    check("命令带 -t", "-t" in _args and "20.000" in _args)
    check("不传 clip 时不出现 -ss/-t",
          "-ss" not in build_compress_steps(
              env, Path("x.mp4"), Path("o.mp4"), _st, _mi(600))[0].args)


def main() -> int:
    with tempfile.TemporaryDirectory(prefix="xiaowan_size_budget_") as work, \
         patch.dict(os.environ, {"XIAOWAN_CONFIG_DIR": work}):
        test_av1_twopass_unit()
        test_fill_helpers_unit()
        test_cqp_unit()
        test_vbv_guard_unit()
        test_fill_policy_unit()
        test_audio_cost_unit()
        test_sample_unit()

    print(f"\n通过 {len(PASS)} 项，失败 {len(FAIL)} 项")
    if FAIL:
        print("失败项：", ", ".join(FAIL))
    return 1 if FAIL else 0


if __name__ == "__main__":
    raise SystemExit(main())
