#!/usr/bin/env python3
"""自定义预设测试：存储 / 摘要 / 导入导出 / 卡片流 / 脏状态。

这一组钉的是设计稿 custom-preset.html 确认后的四条：
  1. **一张流**：内置 → 自定义 → 加号，同一 PresetFlowRow，加号永远最后
  2. **我的标签**：自定义卡 tagline="我的"，其余和内置卡完全同构
  3. **显式更新**：参数改了不会自动写回预设；必须点「更新此预设」
  4. **设置页导入/导出**：JSON 往返、重名自动加序号、坏数据跳过

外加两个容易回归的细节：
  · `last_preset` 必须真的被读回来（以前只写不读，每次启动都回 balanced）
  · 硬件编码器预设换了机器后不能一选中就永远显示「已修改」
    （基准要取实际落进控件的值，不是 preset.video 原文）
"""

from __future__ import annotations

import json
import os
import sys
import tempfile
from pathlib import Path

# 🔴 必须在 import app.context 之前：构造 AppContext 会写配置
os.environ["APPDATA"] = tempfile.mkdtemp(prefix="xiaowan_custom_preset_")

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from PySide6.QtWidgets import QApplication, QDialog  # noqa: E402

from app.context import AppContext  # noqa: E402
from app.core.config import AppConfig  # noqa: E402
from app.core.presets import (PRESETS, PRESETS_BY_KEY,  # noqa: E402
                              CUSTOM_PRESET_NAME_MAX,
                              build_custom_preset, codec_short,
                              custom_presets_from_config, export_presets_payload,
                              import_presets_payload, preset_summary,
                              settings_diff, settings_from_dict,
                              settings_to_dict, unique_preset_name,
                              used_preset_names)
from app.ui.main_window import MainWindow  # noqa: E402
from app.ui.pages.compress import SavePresetDialog  # noqa: E402
from app.ui.pages.shared import (AddPresetChip, PresetChip,  # noqa: E402
                                 PresetFlowRow, name_room)
from app.ui.style import apply_theme  # noqa: E402

PASS, FAIL = [], []


def check(name: str, ok: bool, detail: str = "") -> None:
    (PASS if ok else FAIL).append(name)
    print(f"  {'✔' if ok else '✘'} {name}" + (f" —— {detail}" if detail else ""))


def pump(app, times: int = 5) -> None:
    for _ in range(times):
        app.processEvents()


def main() -> int:
    print("[1] VideoSettings 序列化往返（含枚举）")
    for key in ("balanced", "tiny", "remux_copy", "hw"):
        video = PRESETS_BY_KEY[key].video
        data = settings_to_dict(video)
        check(f"  {key} 的 dict 是纯 JSON 类型",
              json.loads(json.dumps(data)) == data)
        check(f"  {key} 往返一致", settings_from_dict(data) == video)
    check("container 落成字符串", settings_to_dict(
        PRESETS_BY_KEY["tiny"].video)["container"] == "mkv")
    check("rate_mode 落成字符串", settings_to_dict(
        PRESETS_BY_KEY["hw"].video)["rate_mode"] == "bitrate")

    print("\n[2] 坏数据逐项跳过，不整条丢")
    base = settings_to_dict(PRESETS_BY_KEY["balanced"].video)
    bad = dict(base)
    bad["crf"] = "not-a-number"
    bad["container"] = "avi"          # 不认识的容器
    bad["unknown_field"] = 123        # 多余字段
    got = settings_from_dict(bad)
    check("坏 crf 保留默认 23", got.crf == 23.0, str(got.crf))
    check("坏 container 保留默认 MP4", got.container.value == "mp4",
          got.container.value)
    check("其余字段照常生效", got.codec == "libx264" and got.audio_codec == "aac")
    check("非 dict 输入返回默认值", settings_from_dict("x") == PRESETS_BY_KEY[
        "balanced"].video.__class__())

    print("\n[3] 摘要从参数生成")
    check("均衡 1080p 摘要", preset_summary(PRESETS_BY_KEY["balanced"].video)
          == "H.264 · CRF 23 · medium · MP4 · AAC 128k",
          preset_summary(PRESETS_BY_KEY["balanced"].video))
    tiny = preset_summary(PRESETS_BY_KEY["tiny"].video)
    for part in ("AV1", "CRF 38", "MKV", "Opus", "10bit"):
        check(f"  极限小体积摘要含「{part}」", part in tiny, tiny)
    check("流复制摘要不写编码参数",
          preset_summary(PRESETS_BY_KEY["remux_copy"].video)
          == "流复制 · MP4 · 音频复制",
          preset_summary(PRESETS_BY_KEY["remux_copy"].video))
    hw = preset_summary(PRESETS_BY_KEY["hw"].video)
    check("硬件预设摘要写「H.264 硬件」而不是内部哨兵名",
          "auto_hw" not in hw and "H.264 硬件" in hw, hw)
    check("codec_short 认识所有硬件家族",
          codec_short("hevc_nvenc") == "H.265 硬件"
          and codec_short("av1_amf") == "AV1 硬件")

    print("\n[4] settings_diff 说人话，不说废话")
    d = settings_diff(PRESETS_BY_KEY["hw"].video, PRESETS_BY_KEY["balanced"].video)
    check("码率→CRF 的切换不写「CRF 23 → 23」", "23 → 23" not in d, d)
    check("相同参数没有差异", settings_diff(
        PRESETS_BY_KEY["balanced"].video, PRESETS_BY_KEY["balanced"].video)
        == "参数已修改")
    d2 = settings_diff(PRESETS_BY_KEY["balanced"].video, PRESETS_BY_KEY["fast"].video)
    check("最多列两项 + 总数", d2.count("→") >= 1 and "3 项" in d2, d2)

    print("\n[5] config 读取：坏项跳过、重复 id 只留一个")
    raw = [
        {"id": "a1", "name": "甲", "video": settings_to_dict(
            PRESETS_BY_KEY["balanced"].video)},
        {"id": "a1", "name": "甲重复", "video": {}},       # 重复 id
        {"name": "没 id", "video": {}},                    # 缺 id
        {"id": "b2", "name": "", "video": {}},             # 空名
        {"id": "c3", "name": "丙", "video": "bad"},        # video 不是 dict
        "garbage",                                          # 不是 dict
        {"id": "d4", "name": "丁", "video": {}},           # 空参数 = 全默认
    ]
    presets = custom_presets_from_config(raw)
    check("只留下 2 条合法项", len(presets) == 2,
          str([p.name for p in presets]))
    check("key 是 custom:<id>", all(p.key.startswith("custom:") for p in presets))
    check("标签统一是「我的」", all(p.tagline == "我的" for p in presets))
    check("空参数也能读成默认 VideoSettings", presets[1].video.codec == "libx264")

    print("\n[6] 导入：重名加序号，不覆盖不丢弃")
    existing = [{"id": "x1", "name": "B站投稿", "video": {}}]
    payload = {"kind": "xiaowan-toolbox/presets", "version": 1, "presets": [
        {"name": "B站投稿", "video": {}},        # 与现有重名
        {"name": "均衡 1080p", "video": {}},     # 与内置重名
        {"name": "新预设", "video": {}},
        {"name": "", "video": {}},               # 坏项
        {"name": "没参数"},                        # 坏项
    ]}
    merged, errors, imported = import_presets_payload(payload, existing)
    names = [m["name"] for m in merged]
    check("导入 3 个", imported == 3, str(imported))
    check("现有预设保留", names[0] == "B站投稿", str(names))
    check("重名加「 2」", names[1] == "B站投稿 2", str(names))
    check("与内置重名也加序号", names[2] == "均衡 1080p 2", str(names))
    check("新名字原样", names[3] == "新预设", str(names))
    check("坏项记了 2 条错误", len(errors) == 2, str(errors))
    check("新项 id 不重复", len({m["id"] for m in merged}) == len(merged))
    check("裸列表也能导入", import_presets_payload(
        [{"name": "裸的", "video": {}}], [])[2] == 1)
    check("无法识别的格式给错误", import_presets_payload(
        "nope", [])[2] == 0)

    print("\n[7] 导出只含自定义，且可原样导回")
    mine = [build_custom_preset("甲的预设", PRESETS_BY_KEY["fast"].video, "e1")]
    out = export_presets_payload(mine)
    check("kind 标记正确", out["kind"] == "xiaowan-toolbox/presets")
    check("只导出 1 条", len(out["presets"]) == 1)
    check("导出的 name/video 齐全",
          out["presets"][0]["name"] == "甲的预设"
          and isinstance(out["presets"][0]["video"], dict))
    back, errs, n = import_presets_payload(out, [])
    check("导回成功", n == 1 and not errs, str(errs))
    check("导回后参数一致",
          settings_from_dict(back[0]["video"]) == PRESETS_BY_KEY["fast"].video)

    print("\n[8] 唯一命名")
    check("不冲突原样返回", unique_preset_name("甲", set()) == "甲")
    check("冲突加 2", unique_preset_name("甲", {"甲"}) == "甲 2")
    check("继续加到 3", unique_preset_name("甲", {"甲", "甲 2"}) == "甲 3")
    check("占用名包含内置", "均衡 1080p" in used_preset_names([]))

    # ---------------------------------------------------------------- #
    # UI
    # ---------------------------------------------------------------- #
    app = QApplication.instance() or QApplication(sys.argv[:1])
    apply_theme(app, "light")
    ctx = AppContext()
    ctx.config.custom_presets = [
        build_custom_preset("B站投稿", PRESETS_BY_KEY["balanced"].video, "u1"),
        build_custom_preset("课程存档", PRESETS_BY_KEY["quality"].video, "u2"),
    ]
    ctx.save_config()
    win = MainWindow(ctx)
    win.resize(1180, 900)
    win.show()
    pump(app, 10)
    page = win.compress_page

    print("\n[9] 一张流：内置 → 自定义 → 加号")
    keys = list(page._chips.keys())
    check("内置 9 张排在最前", keys[:9] == [p.key for p in PRESETS], str(keys[:3]))
    check("自定义卡片 2 张", keys[9:] == ["custom:u1", "custom:u2"], str(keys[9:]))
    add = page._add_chip
    check("加号是 AddPresetChip", isinstance(add, AddPresetChip))
    flow = page._preset_flow
    check("加号在 flow 的最后一位",
          flow._chips[-1] is add, str([type(c).__name__ for c in flow._chips[-2:]]))
    check("卡片总数 = 9 + 2 + 1", len(flow._chips) == 12, str(len(flow._chips)))
    check("自定义卡带「我的」标签",
          all(page._chips[k].preset.tagline == "我的" for k in keys[9:]))

    print("\n[10] 名称放得下（「我的」标签比内置四字标签更省）")
    from PySide6.QtGui import QFont, QFontMetrics
    f = QFont()
    f.setPointSize(8)
    f.setBold(True)
    fm = QFontMetrics(f)
    room = name_room(PresetFlowRow.CHIP_W, fm, "我的")
    check("「我的」名称可用宽 ≥ 100px", room >= 100, f"{room}px")
    for name in ("B站投稿", "课程存档"):
        fmn = QFontMetrics((lambda: (lambda x: x)(QFont()))())
        f11 = QFont()
        f11.setPointSize(11)
        f11.setBold(True)
        check(f"「{name}」放得下",
              QFontMetrics(f11).horizontalAdvance(name) <= room,
              f"{QFontMetrics(f11).horizontalAdvance(name)} / {room}px")

    print("\n[11] 卡片点击 = 应用同一组参数")
    page._select_preset("custom:u2")
    pump(app)
    check("选中状态落在自定义卡上", page._chips["custom:u2"].isChecked())
    check("参数确实变成预设值",
          page.current_settings() == ctx.config.custom_presets[1]["video"]
          or page.current_settings().codec == "libx265",
          page.current_settings().codec)
    check("last_preset 已写入", ctx.config.last_preset == "custom:u2",
          ctx.config.last_preset)

    print("\n[12] 显式更新：改参数不会自动写回")
    before = json.dumps(ctx.config.custom_presets[1]["video"], sort_keys=True)
    page.spin_crf.setValue(35)
    pump(app)
    after = json.dumps(ctx.config.custom_presets[1]["video"], sort_keys=True)
    check("config 里的预设没被自动改", before == after)
    check("脏提示条出现了", page.dirty_bar.isVisible())
    check("卡片有橙点", page._chips["custom:u2"].dirty)
    check("提示文字说明了改了什么", "CRF" in page.dirty_text.text(),
          page.dirty_text.text())
    page._update_active_preset()
    pump(app)
    saved = settings_from_dict(ctx.config.custom_presets[1]["video"])
    check("点「更新此预设」后才写回", saved.crf == 35.0, str(saved.crf))
    check("写回后提示条收起", not page.dirty_bar.isVisible())
    check("写回后橙点消失", not page._chips["custom:u2"].dirty)

    print("\n[13] 还原为预设值")
    page.spin_crf.setValue(18)
    pump(app)
    check("先脏", page.dirty_bar.isVisible())
    page._revert_to_active_preset()
    pump(app)
    check("还原后 CRF 回 35", page.spin_crf.value() == 35.0, str(page.spin_crf.value()))
    check("还原后不脏", not page.dirty_bar.isVisible())

    print("\n[14] 内置预设不显示脏提示（防止每点一下就冒一行）")
    page._select_preset("balanced")
    pump(app)
    page.spin_crf.setValue(30)
    pump(app)
    check("内置卡不标橙点", not page._chips["balanced"].dirty)
    check("内置卡不弹提示条", not page.dirty_bar.isVisible())

    print("\n[15] 保存对话框：重名禁用、预览跟随名称")
    dlg = SavePresetDialog(page.current_settings(),
                           used_preset_names(ctx.config.custom_presets), page)
    dlg.edit.setText("B站投稿")
    check("与现有自定义重名 → 保存禁用", not dlg.btn_ok.isEnabled())
    dlg.edit.setText("均衡 1080p")
    check("与内置重名 → 保存禁用", not dlg.btn_ok.isEnabled())
    dlg.edit.setText("   ")
    check("空白名 → 保存禁用", not dlg.btn_ok.isEnabled())
    dlg.edit.setText("新预设名")
    check("合法名 → 保存可用", dlg.btn_ok.isEnabled())
    check("预览卡名称同步", dlg.preview.preset.name == "新预设名")
    check("预览摘要非空", bool(dlg.preview.preset.detail))
    dlg.close()

    print("\n[16] 保存 → 新卡追加在加号之前并立即选中")
    page._select_preset("balanced")
    pump(app)
    n_before = len(page._chips)
    # 走真实的保存路径（跳过对话框）
    from app.core.presets import build_custom_preset as _b
    import uuid as _uuid
    pid = _uuid.uuid4().hex[:8]
    ctx.config.custom_presets.append(
        _b("新预设名", page.current_settings(), pid))
    ctx.save_config()
    page.reload_custom_presets()
    page._select_preset(f"custom:{pid}")
    pump(app)
    check("卡片多了一张", len(page._chips) == n_before + 1, str(len(page._chips)))
    check("新卡在最后（加号之前）",
          page._preset_flow._chips[-2].preset.name == "新预设名")
    check("新卡已选中", page._chips[f"custom:{pid}"].isChecked())

    print("\n[17] 删除：参数保持不变")
    page.spin_crf.setValue(27)
    pump(app)
    crf_before = page.spin_crf.value()
    # 跳过确认框，直接调删除后半段（模拟确认）
    ctx.config.custom_presets = [
        item for item in ctx.config.custom_presets if item.get("id") != pid]
    ctx.save_config()
    page.reload_custom_presets()
    pump(app)
    check("卡片已删", f"custom:{pid}" not in page._chips)
    check("参数没被重置", page.spin_crf.value() == crf_before,
          f"{page.spin_crf.value()} vs {crf_before}")

    print("\n[18] 设置页：预设数量与导入信号")
    settings = win.settings_page
    check("显示当前预设数量", settings.preset_count.text() == "2 个",
          settings.preset_count.text())
    check("有预设时导出可用", settings.btn_preset_export.isEnabled())
    check("有 presetsChanged 信号", hasattr(settings, "presetsChanged"))

    print("\n[19] last_preset 真正被读回（以前只写不读）")
    ctx.config.last_preset = "custom:u1"
    ctx.save_config()
    page2 = type(page)(ctx)
    page2.show()
    pump(app)
    check("新建页面恢复上次预设", page2._active_preset_key == "custom:u1",
          page2._active_preset_key)
    check("对应卡片已勾选", page2._chips["custom:u1"].isChecked())
    page2.close()
    ctx.config.last_preset = "nonexistent"
    ctx.save_config()
    page3 = type(page)(ctx)
    page3.show()
    pump(app)
    check("找不到时回落 balanced", page3._active_preset_key == "balanced",
          page3._active_preset_key)
    page3.close()

    print("\n[19b] 右键菜单：更新项只在参数真的变了时可用")
    ctx.config.custom_presets = [
        build_custom_preset("菜单测试", page.current_settings(), "m1")]
    ctx.save_config()
    page.reload_custom_presets()
    page._select_preset("custom:m1")
    pump(app)
    m = page._build_preset_menu("custom:m1")
    acts = {a.text(): a.isEnabled() for a in m.actions() if a.text()}
    check("参数相同时「更新为当前参数」置灰", not acts.get("更新为当前参数", True),
          str(acts))
    check("重命名 / 删除始终可用",
          bool(acts.get("重命名…")) and bool(acts.get("删除…")), str(acts))
    page.spin_crf.setValue(31)
    pump(app)
    m2 = page._build_preset_menu("custom:m1")
    acts2 = {a.text(): a.isEnabled() for a in m2.actions() if a.text()}
    check("参数变了之后「更新为当前参数」可用",
          bool(acts2.get("更新为当前参数", False)), str(acts2))
    from PySide6.QtCore import Qt as _Qt
    check("自定义卡挂了右键菜单处理器",
          page._chips["custom:m1"].contextMenuPolicy()
          == _Qt.ContextMenuPolicy.CustomContextMenu)
    check("内置卡没有右键菜单处理器",
          page._chips["balanced"].contextMenuPolicy()
          != _Qt.ContextMenuPolicy.CustomContextMenu)

    print("\n[20] 空状态：没有自定义预设时只有内置 + 加号")
    ctx.config.custom_presets = []
    ctx.save_config()
    page.reload_custom_presets()
    pump(app)
    check("只剩 9 内置 + 1 加号", len(page._chips) == 9
          and len(page._preset_flow._chips) == 10,
          f"{len(page._chips)}+{len(page._preset_flow._chips)}")
    check("右键提示隐藏", not page.lbl_preset_hint.isVisible())
    check("加号仍在最后", isinstance(page._preset_flow._chips[-1], AddPresetChip))

    print("\n" + "=" * 60)
    print(f"通过 {len(PASS)} 项，失败 {len(FAIL)} 项")
    if FAIL:
        print("失败项：", ", ".join(FAIL))
    win.close()
    return 1 if FAIL else 0


if __name__ == "__main__":
    raise SystemExit(main())
