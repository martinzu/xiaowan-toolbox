#!/usr/bin/env python3
"""自定义预设的参数读写、摘要与导入导出回归。"""

from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from app.core.presets import (PRESETS_BY_KEY,  # noqa: E402
                              CUSTOM_PRESET_NAME_MAX,
                              build_custom_preset, codec_short,
                              custom_presets_from_config, export_presets_payload,
                              import_presets_payload, preset_summary,
                              settings_from_dict,
                              settings_to_dict, unique_preset_name,
                              used_preset_names)

PASS, FAIL = [], []


def check(name: str, ok: bool, detail: str = "") -> None:
    (PASS if ok else FAIL).append(name)
    print(f"  {'✔' if ok else '✘'} {name}" + (f" —— {detail}" if detail else ""))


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

    print("\n[4] config 读取：坏项跳过、重复 id 只留一个")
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

    print("\n[5] 导入：重名加序号，不覆盖不丢弃")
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

    print("\n[6] 导出只含自定义，且可原样导回")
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

    print("\n[7] 唯一命名")
    check("不冲突原样返回", unique_preset_name("甲", set()) == "甲")
    check("冲突加 2", unique_preset_name("甲", {"甲"}) == "甲 2")
    check("继续加到 3", unique_preset_name("甲", {"甲", "甲 2"}) == "甲 3")
    check("占用名包含内置", "均衡 1080p" in used_preset_names([]))

    print("\n" + "=" * 60)
    print(f"通过 {len(PASS)} 项，失败 {len(FAIL)} 项")
    if FAIL:
        print("失败项：", ", ".join(FAIL))
    return 1 if FAIL else 0


if __name__ == "__main__":
    raise SystemExit(main())
