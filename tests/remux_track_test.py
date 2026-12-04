#!/usr/bin/env python3
"""封装混流：选音轨 / 选字幕 测试。

钉的是 2026-11-29 用户确认的五条：
  1. 音轨、字幕都用「多选下拉」，能精确选第几条
  2. 默认音轨可改（字幕同理）—— -disposition 真的生效
  3. MP4/MOV 的内嵌字幕默认全选保留（文本转 mov_text）
  4. 外挂字幕只保留「自动匹配同名文件」
  5. 音轨码率单位分离（数字框 + 独立 kbps 标签）

外加本轮修掉的真 bug：
  · **WebM + 字幕必然失败**：旧代码给 `-c:s srt`，WebM 只认 webvtt（实测）
  · **MP4/MOV 静默丢掉全部内嵌字幕**：旧代码只在 MKV 映射 `0:s?`
"""

from __future__ import annotations

import json
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from app.core.commands import build_remux_steps  # noqa: E402
from app.core.config import AppConfig  # noqa: E402
from app.core.ffmpeg import FFmpegEnv, probe  # noqa: E402
from app.core.pipeline import build_remux_task  # noqa: E402
from app.core.presets import Container  # noqa: E402

PASS, FAIL = [], []


def check(name: str, ok: bool, detail: str = "") -> None:
    (PASS if ok else FAIL).append(name)
    print(f"  {'✔' if ok else '✘'} {name}" + (f" —— {detail}" if detail else ""))


def run(step_or_args):
    args = step_or_args.args if hasattr(step_or_args, "args") else step_or_args
    return subprocess.run(args, capture_output=True)


def stream_tags(path: Path) -> list[tuple]:
    """[(index, codec_type, language, default)] —— 只取音轨/字幕。"""
    env = FFmpegEnv().refresh()
    js = json.loads(subprocess.run(
        [env.ffprobe, "-v", "error", "-show_streams", "-of", "json", str(path)],
        capture_output=True, text=True).stdout)
    out = []
    for s in js["streams"]:
        if s["codec_type"] in ("audio", "subtitle"):
            out.append((s["index"], s["codec_type"],
                        (s.get("tags") or {}).get("language", ""),
                        s["disposition"]["default"]))
    return out


def main() -> int:
    env = FFmpegEnv().refresh()
    if not env.ready:
        print("找不到 ffmpeg")
        return 2
    work = Path(tempfile.mkdtemp(prefix="remux_track_"))
    print(f"测试目录：{work}\n")

    # ---------- 造素材：3 音轨（chi/eng/jpn，chi 默认）+ 2 ASS 字幕（chi/eng） ----------
    sub1, sub2 = work / "cn.ass", work / "en.ass"
    for pth, txt in ((sub1, "中文"), (sub2, "English")):
        pth.write_text(f"""[Script Info]
ScriptType: v4.00+
[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour
Style: Big,Arial,48,&H0000FFFF
[Events]
Format: Layer, Start, End, Style, Text
Dialogue: 0,0:00:00.00,0:00:02.00,Big,{txt}
""", encoding="utf-8")
    src = work / "multi.mkv"
    r = subprocess.run([env.ffmpeg, "-y", "-hide_banner", "-loglevel", "error",
        "-f", "lavfi", "-i", "color=c=black:s=320x240:d=2",
        "-f", "lavfi", "-i", "sine=frequency=440:duration=2",
        "-f", "lavfi", "-i", "sine=frequency=880:duration=2",
        "-f", "lavfi", "-i", "sine=frequency=1320:duration=2",
        "-i", str(sub1), "-i", str(sub2),
        "-map", "0:v", "-map", "1:a", "-map", "2:a", "-map", "3:a",
        "-map", "4:s", "-map", "5:s",
        "-c:v", "libx264", "-c:a", "aac", "-c:s", "ass",
        "-metadata:s:a:0", "language=chi", "-metadata:s:a:1", "language=eng",
        "-metadata:s:a:2", "language=jpn",
        "-metadata:s:s:0", "language=chi", "-metadata:s:s:1", "language=eng",
        "-disposition:a:0", "default", "-disposition:a:1", "0",
        "-disposition:a:2", "0",
        "-disposition:s:0", "default", "-disposition:s:1", "0",
        str(src)], capture_output=True)
    check("测试素材生成成功", src.exists(), r.stderr.decode()[-120:])
    info = probe(env, src)
    check("素材有 3 条音轨 2 条字幕",
          len(info.audios) == 3 and len(info.subtitles) == 2,
          f"{len(info.audios)} 音轨 / {len(info.subtitles)} 字幕")

    print("\n[1] 音轨：按序号精确选择")
    dst = work / "pick_a.mkv"
    step = build_remux_steps(env, src, dst, Container.MKV,
                             audio_tracks=[1], audio_codec="copy")[0]
    code = run(step).returncode
    tags = stream_tags(dst) if dst.exists() else []
    check("只选第 2 条（eng）→ 成功", code == 0, str(code))
    check("输出只有 1 条音轨且是 eng",
          len([t for t in tags if t[1] == "audio"]) == 1
          and [t for t in tags if t[1] == "audio"][0][2] == "eng", str(tags))

    dst = work / "pick_a2.mkv"
    step = build_remux_steps(env, src, dst, Container.MKV,
                             audio_tracks=[0, 2], audio_codec="copy")[0]
    run(step)
    auds = [t for t in stream_tags(dst) if t[1] == "audio"] if dst.exists() else []
    check("选第 1+3 条 → 输出两条且顺序一致",
          [a[2] for a in auds] == ["chi", "jpn"], str(auds))

    print("\n[2] 默认音轨真的能改（-disposition）")
    dst = work / "default_a.mkv"
    step = build_remux_steps(env, src, dst, Container.MKV, audio_tracks=[0, 1, 2],
                             audio_codec="copy", default_audio=1)[0]
    code = run(step).returncode
    auds = [t for t in stream_tags(dst) if t[1] == "audio"] if dst.exists() else []
    check("MKV：第 2 条变成默认", code == 0
          and [a[2] for a in auds if a[3]] == ["eng"], str(auds))
    check("MKV：其余轨 default=0",
          all(a[3] == 0 for a in auds if a[2] != "eng"), str(auds))

    for ext in ("mp4", "mov"):
        dst = work / f"default_a.{ext}"
        step = build_remux_steps(env, src, dst, Container(ext), audio_tracks=[0, 1],
                                 audio_codec="copy", default_audio=1)[0]
        code = run(step).returncode
        auds = [t for t in stream_tags(dst) if t[1] == "audio"] if dst.exists() else []
        check(f"{ext.upper()}：第 2 条变成默认", code == 0
              and [a[2] for a in auds if a[3]] == ["eng"], str(auds))

    print("\n[3] 默认轨必须是已选中的轨（后端拒绝）")
    try:
        build_remux_steps(env, src, work / "bad.mkv", Container.MKV,
                          audio_tracks=[0, 1], default_audio=2)
        check("默认轨不在选中列表里 → 抛 ValueError", False, "没抛")
    except ValueError as exc:
        check("默认轨不在选中列表里 → 抛 ValueError", "default_audio" in str(exc),
              str(exc)[:80])

    print("\n[4] 字幕：按序号精确选择 + 容器转码格式")
    # MKV：copy（ASS 保持 ASS）
    dst = work / "pick_s.mkv"
    step = build_remux_steps(env, src, dst, Container.MKV,
                             subtitle_tracks=[1])[0]
    code = run(step).returncode
    subs = [t for t in stream_tags(dst) if t[1] == "subtitle"] if dst.exists() else []
    check("MKV 只选第 2 条字幕", code == 0 and len(subs) == 1
          and subs[0][2] == "eng", str(subs))
    check("MKV 字幕保持 ASS（copy）",
          "ass" in [s.codec_name for s in probe(env, dst).subtitles], 
          str([s.codec_name for s in probe(env, dst).subtitles]))

    # MP4：mov_text
    dst = work / "pick_s.mp4"
    step = build_remux_steps(env, src, dst, Container.MP4,
                             subtitle_tracks=[0, 1])[0]
    code = run(step).returncode
    subs = [s for s in probe(env, dst).subtitles] if dst.exists() else []
    check("MP4 两条字幕都保留", code == 0 and len(subs) == 2,
          str([(s.codec_name, s.language) for s in subs]))
    check("MP4 字幕转成 mov_text",
          all(s.codec_name == "mov_text" for s in subs), str(subs))

    # MOV：mov_text
    dst = work / "pick_s.mov"
    step = build_remux_steps(env, src, dst, Container.MOV,
                             subtitle_tracks=[0])[0]
    run(step)
    subs = [s for s in probe(env, dst).subtitles] if dst.exists() else []
    check("MOV 字幕转成 mov_text", len(subs) == 1 and subs[0].codec_name == "mov_text",
          str(subs))

    # WebM：webvtt（**旧代码这里是 srt，必挂**）
    webm_src = work / "vp9.mkv"
    subprocess.run([env.ffmpeg, "-y", "-hide_banner", "-loglevel", "error",
        "-f", "lavfi", "-i", "color=c=black:s=320x240:d=2",
        "-f", "lavfi", "-i", "sine=frequency=440:duration=2",
        "-i", str(sub1), "-map", "0:v", "-map", "1:a", "-map", "2:s",
        "-c:v", "libvpx-vp9", "-c:a", "libopus", "-c:s", "ass",
        "-metadata:s:s:0", "language=chi", str(webm_src)], capture_output=True)
    dst = work / "pick_s.webm"
    step = build_remux_steps(env, webm_src, dst, Container.WEBM,
                             subtitle_tracks=[0])[0]
    code = run(step).returncode
    subs = [s for s in probe(env, dst).subtitles] if dst.exists() else []
    check("WebM + 字幕能成功（回归旧 bug）", code == 0, f"rc={code}")
    check("WebM 字幕是 webvtt", len(subs) == 1 and subs[0].codec_name == "webvtt",
          str(subs))

    print("\n[5] 默认字幕")
    dst = work / "default_s.mkv"
    step = build_remux_steps(env, src, dst, Container.MKV, subtitle_tracks=[0, 1],
                             default_subtitle=1)[0]
    run(step)
    subs = [t for t in stream_tags(dst) if t[1] == "subtitle"] if dst.exists() else []
    check("第 2 条字幕变成默认", [s[2] for s in subs if s[3]] == ["eng"], str(subs))

    print("\n[6] 图形字幕：MP4/MOV 必须拒绝（后端兜底，不只靠 UI）")
    try:
        build_remux_steps(env, src, work / "pgs.mp4", Container.MP4,
                          subtitle_tracks=[0],
                          subtitle_codecs=["hdmv_pgs_subtitle"])
        check("PGS + MP4 → 抛 ValueError", False, "没抛")
    except ValueError as exc:
        check("PGS + MP4 → 抛 ValueError", "图形字幕" in str(exc), str(exc)[:80])
    # MKV 允许
    try:
        build_remux_steps(env, src, work / "pgs.mkv", Container.MKV,
                          subtitle_tracks=[0],
                          subtitle_codecs=["hdmv_pgs_subtitle"])
        check("PGS + MKV → 允许", True)
    except ValueError as exc:
        check("PGS + MKV → 允许", False, str(exc)[:60])

    print("\n[7] 外挂字幕：语言元数据编号要跳过内嵌字幕")
    ext = work / "extra.srt"
    ext.write_text("1\n00:00:00,000 --> 00:00:02,000\n外挂\n", encoding="utf-8")
    dst = work / "ext_sub.mkv"
    step = build_remux_steps(env, src, dst, Container.MKV,
                             subtitle_tracks=[0],
                             subtitle_files=[ext], subtitle_langs=["eng"])[0]
    run(step)
    subs = [t for t in stream_tags(dst) if t[1] == "subtitle"] if dst.exists() else []
    check("外挂语言写在第 2 条字幕上（不能被内嵌抢占）",
          len(subs) == 2 and subs[0][2] == "chi" and subs[1][2] == "eng",
          str(subs))

    print("\n[8] 旧接口向后兼容（audio_mode）")
    for mode, want in (("all", 3), ("first", 1), ("none", 0)):
        dst = work / f"compat_{mode}.mkv"
        step = build_remux_steps(env, src, dst, Container.MKV, audio_mode=mode)[0]
        run(step)
        n = len([t for t in stream_tags(dst) if t[1] == "audio"]) if dst.exists() else -1
        check(f"audio_mode={mode} → {want} 条音轨", n == want, str(n))

    print("\n[9] 全不选 = 不要（-an，且不写 -c:a copy）")
    args = build_remux_steps(env, src, work / "noa.mkv", Container.MKV,
                             audio_tracks=[])[0].args
    check("audio_tracks=[] → -an", "-an" in args, str(args[-8:]))
    check("audio_tracks=[] → 不写 -c:a copy", "-c:a" not in args, str(args[-8:]))

    print("\n[10] build_remux_task 把选中的轨道传给命令")
    cfg = AppConfig(output_mode="custom", output_dir=str(work / "out"))
    _env = env

    class _Ctx:
        config = cfg
        env = _env
    ctx = _Ctx()
    (work / "out").mkdir(exist_ok=True)
    task = build_remux_task(ctx, src, info, Container.MKV,
                            audio_tracks=[2], subtitle_tracks=[1],
                            default_audio=2, default_subtitle=1,
                            embed_subtitles=False)
    args = task.steps[0].args
    check("命令里有 0:a:2 的映射", "0:a:2?" in args, str([a for a in args if "0:a" in a]))
    check("命令里有 0:s:1 的映射", "0:s:1?" in args, str([a for a in args if "0:s" in a]))
    # 默认音轨是源里的第 3 条（相对序号 2），它落在输出的第 1 位 → a:0
    check("命令里有默认音轨 disposition（-disposition:a:0 default）",
          args.count("-disposition:a:0") == 1
          and args[args.index("-disposition:a:0") + 1] == "default",
          str([x for x in args if x.startswith("-disposition")]))
    check("命令里有默认字幕 disposition（-disposition:s:0 default）",
          args.count("-disposition:s:0") == 1
          and args[args.index("-disposition:s:0") + 1] == "default",
          str([x for x in args if x.startswith("-disposition")]))

    print("\n[11] 追加额外音频时 src_audio_count 按**选中数**算")
    extra = work / "extra_a.m4a"
    subprocess.run([env.ffmpeg, "-y", "-hide_banner", "-loglevel", "error",
        "-f", "lavfi", "-i", "sine=frequency=1000:duration=2",
        "-c:a", "aac", str(extra)], capture_output=True)
    task = build_remux_task(ctx, src, info, Container.MKV,
                            audio_tracks=[0, 2], extra_audio=extra,
                            extra_audio_replace=False)
    args = task.steps[0].args
    # 选中 2 条源音轨 → 新音轨是输出里的第 3 条（索引 2）
    check("追加音轨序号按选中数算（-c:a:2）", "-c:a:2" in args,
          str([a for a in args if a.startswith("-c:a")]))

    print("\n[11b] UI 交互回归：点击勾选框/默认圈不能把面板搞坏")
    # 🔴 用户实测 bug（2026-11-29）：拖入真实文件后点一下音轨复选框，
    # 下拉菜单变成白色横条 / 整个白屏。
    # 根因：_on_row_toggled 里调 _rebuild_panel()，把正在发信号的 QCheckBox
    # 和它所在行 deleteLater 了 —— Qt 在信号处理中删除信号发出者。
    # 这里直接测控件本体（不启整个 MainWindow，避免拖进无关依赖）。
    from PySide6.QtCore import Qt as _Qt
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import QApplication, QPushButton, QWidget

    from app.ui.pages.remux_tracks import TrackCombo, TrackItem
    from app.ui.style import apply_theme

    ui_app = QApplication.instance() or QApplication([])
    apply_theme(ui_app, "light")
    host = QWidget()
    host.resize(600, 600)
    combo = TrackCombo("音轨", show_default=True)
    combo.setParent(host)
    combo.move(20, 20)
    combo.set_items([
        TrackItem(index=0, main="AC3 · 立体声 · 48 kHz", meta="日语", is_default=True),
        TrackItem(index=1, main="AC3 · 立体声 · 48 kHz", meta="国语"),
        TrackItem(index=2, main="AC3 · 立体声 · 48 kHz", meta="粤语"),
    ], "勾选的音轨会全部装进输出。")
    host.show()
    for _ in range(20):
        ui_app.processEvents()

    combo.showPopup()
    for _ in range(20):
        ui_app.processEvents()
    panel = combo._panel
    size_before = panel.size()
    check("面板初始尺寸合理（不是 14px 白条）", size_before.height() > 150,
          str(size_before))

    QTest.mouseClick(combo._rows[1].chk, _Qt.MouseButton.LeftButton)
    for _ in range(20):
        ui_app.processEvents()
    check("点击后第 2 条真的取消勾选", 1 not in combo._checked, str(combo._checked))
    check("点击后面板尺寸没变（不是白条）", panel.size() == size_before,
          f"{size_before} → {panel.size()}")
    try:
        states = [(r.item.index, r.chk.isChecked()) for r in combo._rows]
        alive = True
    except RuntimeError:
        states, alive = [], False
    check("点击后行对象仍然可用（没被 deleteLater）", alive, str(states))

    QTest.mouseClick(combo._rows[1].chk, _Qt.MouseButton.LeftButton)
    for _ in range(20):
        ui_app.processEvents()
    check("再点一次恢复勾选", 1 in combo._checked, str(combo._checked))

    QTest.mouseClick(combo._rows[2].radio, _Qt.MouseButton.LeftButton)
    for _ in range(20):
        ui_app.processEvents()
    check("点默认圈 → 默认轨变成第 3 条", combo._default == 2, str(combo._default))
    check("点默认圈后面板尺寸没变", panel.size() == size_before, str(panel.size()))

    btns = {b.text(): b for b in panel.findChildren(QPushButton)}
    QTest.mouseClick(btns["全不选"], _Qt.MouseButton.LeftButton)
    for _ in range(20):
        ui_app.processEvents()
    check("全不选后一条不剩", combo._checked == set(), str(combo._checked))
    check("全不选后面板尺寸没变", panel.size() == size_before, str(panel.size()))
    check("全不选后默认轨清空", combo._default is None, str(combo._default))
    QTest.mouseClick(btns["全选"], _Qt.MouseButton.LeftButton)
    for _ in range(20):
        ui_app.processEvents()
    check("全选后三条都回来", combo._checked == {0, 1, 2}, str(combo._checked))
    host.close()

    print("\n[12] 音轨重编码 + 多条：同一套参数")
    dst = work / "recode.mkv"
    step = build_remux_steps(env, src, dst, Container.MKV, audio_tracks=[0, 1],
                             audio_codec="aac", audio_bitrate_kbps=128)[0]
    run(step)
    auds = probe(env, dst).audios if dst.exists() else []
    check("两条音轨都重编码成功", len(auds) == 2, str(len(auds)))

    shutil.rmtree(work, ignore_errors=True)
    print("\n" + "=" * 56)
    print(f"通过 {len(PASS)} 项，失败 {len(FAIL)} 项")
    for n in FAIL:
        print(f"  失败：{n}")
    return 0 if not FAIL else 1


if __name__ == "__main__":
    raise SystemExit(main())
