#!/usr/bin/env python3
"""引擎测试：任务队列 / 进度信号 / 并发 / 取消（不打开窗口）。"""

from __future__ import annotations

import os
import subprocess
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from app.core.config import AppConfig  # noqa: E402
from app.core.engine import QueueManager  # noqa: E402
from app.core.ffmpeg import FFmpegEnv  # noqa: E402
from app.core.pipeline import build_audio_task, build_compress_task  # noqa: E402
from app.core.presets import PRESETS_BY_KEY  # noqa: E402
from app.core.task import TaskStatus  # noqa: E402

PASS, FAIL = [], []


def check(name: str, ok: bool, detail: str = "") -> None:
    (PASS if ok else FAIL).append(name)
    print(f"  {'✔' if ok else '✘'} {name}" + (f" —— {detail}" if detail else ""))


def make_sample(env, path: Path, seconds: int) -> bool:
    return subprocess.run([
        env.ffmpeg, "-hide_banner", "-y",
        "-f", "lavfi", "-i", "testsrc2=size=1280x720:rate=30",
        "-f", "lavfi", "-i", "sine=frequency=440:sample_rate=48000",
        "-t", str(seconds),
        "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p",
        "-c:a", "aac", "-b:a", "128k", str(path),
    ], capture_output=True).returncode == 0


def run_queue(mgr: QueueManager, timeout_s: float) -> None:
    """等待队列结束，超时后由调用方检查剩余任务。"""
    deadline = time.monotonic() + timeout_s
    while any(t.is_active for t in mgr.tasks) and time.monotonic() < deadline:
        time.sleep(0.02)
    remaining = [t for t in mgr.tasks if t.is_active]
    if remaining:
        print(f"  （等待超时 {timeout_s:.0f}s，仍有 {len(remaining)} 个任务未结束）")


def main() -> int:
    env = FFmpegEnv().refresh()
    if not env.ready:
        print("找不到 ffmpeg")
        return 2
    print(f"ffmpeg: {env.ffmpeg}\n")

    work = Path(tempfile.mkdtemp(prefix="xiaowan_engine_"))
    src = work / "input.mp4"
    if not make_sample(env, src, 20):
        print("素材生成失败")
        return 2

    cfg = AppConfig()
    cfg.output_dir = str(work / "out")
    cfg.output_mode = "custom"
    cfg.concurrency = 2

    mgr = QueueManager(lambda: env, lambda: cfg)

    updates: list[float] = []
    mgr.taskUpdated.connect(lambda tid: updates.append(mgr.get(tid).progress)
                            if mgr.get(tid) else None)

    # ---------------- 场景 1：批量 + 进度 ---------------- #
    print("[1] 批量压缩 + 进度上报")
    settings = PRESETS_BY_KEY["fast"].video
    tasks = [build_compress_task(type("C", (), {"env": env, "config": cfg})(),
                                 src, None, settings) for _ in range(3)]
    for t in tasks:
        if t.info is None:
            from app.core.ffmpeg import probe
            t.info = probe(env, src)
    mgr.add_many(tasks)
    run_queue(mgr, 300)          # 机器忙时 120s 实测不够（批量回归里踩过）

    ok = all(t.status == TaskStatus.DONE for t in tasks)
    # 先单独断言"都跑完了"这个前提：否则下面几条全是它的连锁失败，
    # 报错看起来像功能坏了，实际只是没等到
    check("前提：3 个任务都已结束（非 running/waiting）",
          all(t.is_finished for t in tasks),
          "、".join(f"{t.status.value}" for t in tasks))
    check("3 个任务全部完成", ok,
          "、".join(f"{t.status.value}:{t.progress:.0%}" for t in tasks))
    check("同名任务各自生成独立文件",
          len({t.dst for t in tasks}) == len(tasks) and all(t.dst.exists() for t in tasks),
          f"{sum(t.out_size for t in tasks) / 1024:.0f} KB 合计")
    check("进度最终到 100%", all(abs(t.progress - 1.0) < 1e-6 for t in tasks))
    check("进度是渐进上报的", len(updates) > 10, f"{len(updates)} 次刷新")
    check("速度信息已解析", any(t.speed for t in tasks),
          "、".join(sorted({t.speed for t in tasks if t.speed})))
    check("剩余时间已解析", any(t.eta >= 0 for t in tasks))
    check("压缩比合理", all(0.01 < t.ratio < 1.5 for t in tasks),
          "、".join(f"{t.ratio:.0%}" for t in tasks))

    # ---------------- 场景 2：音频任务混排 ---------------- #
    print("\n[2] 压缩 + 音频混合队列")
    from app.core.presets import AUDIO_FORMATS
    a_task = build_audio_task(type("C", (), {"env": env, "config": cfg})(),
                              src, None, "mp3", "libmp3lame", 192)
    mgr.add(a_task)
    run_queue(mgr, 60)
    check("音频任务完成", a_task.status == TaskStatus.DONE and a_task.dst.exists(),
          a_task.dst.name if a_task.dst.exists() else str(a_task.error))

    # ---------------- 场景 3：取消 ---------------- #
    print("\n[3] 运行中取消")
    # 直接构造慢速设置，不借用预设（预设的编码器可能变化）
    from app.core.presets import VideoSettings as _VS
    slow = _VS(codec="libx265", crf=28, preset="veryslow", audio_codec="aac",
               audio_bitrate_kbps=96)
    big = work / "big.mp4"
    make_sample(env, big, 60)
    cancel_task = build_compress_task(type("C", (), {"env": env, "config": cfg})(),
                                      big, None, slow)
    from app.core.ffmpeg import probe
    cancel_task.info = probe(env, big)
    mgr.add(cancel_task)
    deadline = time.monotonic() + 20
    while time.monotonic() < deadline and cancel_task.status != TaskStatus.RUNNING:
        time.sleep(0.02)
    time.sleep(1.0)
    mgr.cancel(cancel_task.id)
    run_queue(mgr, 30)
    check("任务被取消", cancel_task.status == TaskStatus.CANCELED,
          cancel_task.status.value)
    check("半成品文件已清理", not cancel_task.dst.exists(),
          cancel_task.dst.name)

    # ---------------- 场景 3b：临时件清理（.best 不许残留） ---------------- #
    print("\n[3b] 取消 / 预检失败都不许留 .best 副本")
    from app.core.engine import _best_path
    from app.core.size_service import build_size_task
    from app.core.presets import Container, VideoSettings

    ctx_like = type("C", (), {"env": env, "config": cfg})()
    # 取消路径：手动放一个 .best，模拟修正阶段留下的副本
    tc = build_size_task(ctx_like, big, None,
                         VideoSettings(codec="libx264", preset="veryslow",
                                       container=Container.MKV),
                         1.0, audio_mode="none", policy="strict")
    tc.info = probe(env, big)
    best_c = _best_path(tc.dst)
    best_c.parent.mkdir(parents=True, exist_ok=True)
    best_c.write_bytes(b"fake")
    mgr.add_many([tc])
    for _ in range(10):
        time.sleep(0.02)
    mgr.cancel(tc.id)
    deadline = time.monotonic() + 30
    while time.monotonic() < deadline and not tc.is_finished:
        time.sleep(0.02)
    check("取消后 .best 已清理", not best_c.exists(), str(best_c))

    # 预检失败路径：不可行时是 return 早退，不走 except 分支
    tf = build_size_task(ctx_like, big, None,
                         VideoSettings(codec="libx264", preset="ultrafast",
                                       container=Container.MKV),
                         0.0001, audio_mode="none", policy="strict")
    tf.info = probe(env, big)
    best_f = _best_path(tf.dst)
    best_f.parent.mkdir(parents=True, exist_ok=True)
    best_f.write_bytes(b"fake")
    mgr.add_many([tf])
    deadline = time.monotonic() + 60
    while time.monotonic() < deadline and not tf.is_finished:
        time.sleep(0.02)
    check("预检失败后 .best 已清理", not best_f.exists(), str(best_f))

    # ---------------- 场景 4：并发限制 ---------------- #
    print("\n[4] 并发数限制")
    cfg.concurrency = 1
    t1 = build_compress_task(type("C", (), {"env": env, "config": cfg})(), big, None, slow)
    t2 = build_compress_task(type("C", (), {"env": env, "config": cfg})(), big, None, slow)
    for t in (t1, t2):
        t.info = probe(env, big)
    mgr.add_many([t1, t2])
    deadline = time.monotonic() + 15
    while time.monotonic() < deadline and mgr.running_count() < 1:
        time.sleep(0.02)
    check("并发=1 时只跑一个任务",
          mgr.running_count() == 1 and mgr.waiting_count() == 1,
          f"running={mgr.running_count()} waiting={mgr.waiting_count()}")
    mgr.clear_all()
    run_queue(mgr, 10)

    # ---------------- 场景 5：原子输出 ---------------- #
    print("\n[5] 原子输出：目标路径要么不存在、要么完整")
    from app.core.engine import _part_path, _best_path
    from app.core.presets import Container, VideoSettings

    ctx_like = type("C", (), {"env": env, "config": cfg})()
    st5 = VideoSettings(codec="libx264", preset="ultrafast",
                        container=Container.MKV)
    t5 = build_size_task(ctx_like, big, probe(env, big), st5, 2.0,
                         audio_mode="none", policy="strict")
    part5 = _part_path(t5.dst)
    mgr.add_many([t5])
    run_queue(mgr, 300)
    check("任务完成", t5.status == TaskStatus.DONE, t5.error or "")
    check("产物在正式路径上", t5.dst.exists())
    check("中间产物 .part 已改名，不残留", not part5.exists(), str(part5))
    check("产物不是空文件", t5.dst.exists() and t5.dst.stat().st_size > 1024,
          f"{t5.dst.stat().st_size if t5.dst.exists() else 0} 字节")

    # 显式启用覆盖时，同名文件在编码成功前保持原样。
    cfg.overwrite = True
    t6 = build_size_task(ctx_like, big, probe(env, big), st5, 2.0,
                         audio_mode="none", policy="strict")
    original = b"ORIGINAL-CONTENT-MUST-SURVIVE"
    t6.dst.write_bytes(original)
    mgr.add_many([t6])
    saw_intact = False
    deadline = time.monotonic() + 300
    while time.monotonic() < deadline and not t6.is_finished:
        time.sleep(0.02)
        if t6.dst.exists() and t6.dst.stat().st_size == len(original):
            saw_intact = True
    check("编码期间原同名文件保持完好", saw_intact)
    check("完成后才被原子替换成视频",
          t6.status == TaskStatus.DONE and t6.dst.stat().st_size > 1024,
          f"{t6.dst.stat().st_size if t6.dst.exists() else 0} 字节")
    cfg.overwrite = False

    # ---------------- 场景 6：日志不许重复，失败信息要立刻可读 ---------------- #
    print("\n[6] 日志：命令不重复、失败信息不用等信号")
    cmds = [str(l) for l in t5.log if str(l).startswith("$")]
    check("每条命令只出现一次", len(cmds) == len(set(cmds)),
          f"{len(cmds)} 条 / {len(set(cmds))} 条唯一")
    check("两遍编码 → 恰好 2 条命令", len(cmds) == 2, f"{len(cmds)} 条")

    # 失败时 task.error 必须立刻是人话（不能只给"详情见日志"）
    t7 = build_size_task(ctx_like, big, probe(env, big), st5, 2.0,
                         audio_mode="none", policy="strict")
    t7.steps[-1].args = [("bogus_encoder_xyz" if a == "libx264" else a)
                         for a in t7.steps[-1].args]
    mgr.add_many([t7])
    run_queue(mgr, 120)
    check("失败任务的状态是 FAILED", t7.status == TaskStatus.FAILED,
          t7.status.value)
    # 不额外 pump：验证日志在任务结束那一刻就已经完整
    err_text = (t7.error or "") + "\n" + "\n".join(str(l) for l in t7.log)
    check("错误信息不是笼统的「详情见日志」",
          "详情见日志" not in (t7.error or ""), (t7.error or "")[:50])
    check("日志里能看到编码器找不到", "ncoder" in err_text or "ncoding" in err_text,
          err_text[-90:].replace("\n", " | "))

    print("\n[8] 后台运行：降进程优先级，而不是减线程")
    from app.core.commands import _threads_for_one_job
    from app.core.engine import _background_preexec

    # 平台契约：Windows 用进程句柄改，POSIX 用 preexec —— 两者不能混
    if sys.platform.startswith("win"):
        check("Windows 上 preexec 返回 None（不该用 fork 钩子）",
              _background_preexec() is None)
    else:
        check("POSIX 上 preexec 是可调用对象",
              callable(_background_preexec()))

    # 🔴 核心：降优先级**不能**顺手减线程 —— 两者是不同的手段。
    # 减线程直接牺牲吞吐（实测慢 8~23%）；降优先级只在别人抢 CPU 时让路，
    # 空闲时全速（实测 0.76s vs 0.76s，完全一样）。
    # 所以线程数现在恒为 None（交给 ffmpeg），与 background_mode 无关。
    check("线程数不随并发设置变化（已交给 ffmpeg 自动）",
          all(_threads_for_one_job(c) is None for c in (1, 2, 4, 8)),
          str([_threads_for_one_job(c) for c in (1, 2, 4, 8)]))

    # 后台运行开关不碰任务参数 —— 它只改进程优先级
    _cfg = AppConfig()
    check("后台运行默认关闭（全速是默认预期）",
          _cfg.background_mode is False)

    if os.name == "posix":
        proc = subprocess.run(
            [sys.executable, "-c", "import os; print(os.nice(0))"],
            preexec_fn=_background_preexec(),
            capture_output=True, text=True, check=True,
        )
        before, after = os.nice(0), int(proc.stdout.strip())
        check("后台模式只调高子进程的 nice 值", after > before, f"{before} → {after}")

    print("\n" + "=" * 56)
    print(f"通过 {len(PASS)} 项，失败 {len(FAIL)} 项")
    for name in FAIL:
        print(f"  失败：{name}")
    print(f"测试目录：{work}")
    return 1 if FAIL else 0


if __name__ == "__main__":
    raise SystemExit(main())
