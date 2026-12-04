#!/usr/bin/env python3
"""验证 FFmpeg 速度参数、硬件编码器回退和 AV1 量化范围。"""

from __future__ import annotations

import sys
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from app.core.commands import can_cqp, cqp_args, qp_max, _speed_args  # noqa: E402
from app.core.ffmpeg import _probe_failure_reason  # noqa: E402
from app.core.presets import (HW_ENCODER_LABEL, codec_available, hw_candidates,  # noqa: E402
                              hw_unusable_reason, resolve_codec, resolve_hw_encoder)

PASS, FAIL = [], []


def check(name: str, ok: bool, detail: str = "") -> None:
    (PASS if ok else FAIL).append(name)
    print(("  ✔ " if ok else "  ✘ ") + name + (" —— " + detail if detail else ""))


class _FakeEnv:
    """假环境，只为验证编码器门控：不必真换显卡就能造出「用不了」的机器。

    compiled = ffmpeg 里编进去了哪些编码器（`-encoders` 能看到）；
    usable   = 这台机器上真能跑通的（试编结果）。两者是两回事 ——
    h264_qsv 常年出现在列表里，没 Intel 显卡时一跑就报错。
    """

    ready = True
    # 🔴 必须有：resolve_hw_encoder 开头就查 env.ffmpeg，缺了它一律返回 None，
    # 于是"全都不可用"—— 第一版假 env 就是这样，看着通过其实是碰巧。
    ffmpeg = "ffmpeg"

    def __init__(self, compiled, usable,
                 reason: str = "驱动过旧（需要 610 以上）",
                 reasons: dict | None = None):
        self._compiled = set(compiled)
        self._usable = set(usable)
        self._reason = reason
        #: 按编码器分别指定原因（多厂商场景要造出"两家各说各话"）
        self._reasons = dict(reasons or {})

    def encoder_available(self, name: str) -> bool:
        return name in self._compiled

    def encoder_usable(self, name: str, extra=None) -> bool:
        return name in self._usable

    def unusable_reason(self, name: str) -> str:
        if name not in self._compiled:
            return ""
        return self._reasons.get(name, self._reason)

    def ten_bit_reason(self, name: str) -> str:
        return ""

    def encoder_usable_10bit(self, name: str) -> bool:
        return True


def main() -> int:
    print("\n[2] 档位真的会进 ffmpeg 命令")
    check("NVENC medium → p4", _speed_args("h264_nvenc", "medium") == ["-preset", "p4"],
          str(_speed_args("h264_nvenc", "medium")))
    check("NVENC veryslow → p7",
          _speed_args("hevc_nvenc", "veryslow") == ["-preset", "p7"],
          str(_speed_args("hevc_nvenc", "veryslow")))
    check("QSV 不产出 -preset", _speed_args("h264_qsv", "medium") == [],
          str(_speed_args("h264_qsv", "medium")))
    check("AMF 产出 -quality",
          _speed_args("h264_amf", "slow") == ["-quality", "quality"],
          str(_speed_args("h264_amf", "slow")))

    print("\n[6] 慢档在目标体积模式下确实传到了命令里")
    from app.core.presets import Container, VideoSettings
    from app.core.size_service import _video_args
    settings = VideoSettings(codec="libx264", preset="veryslow",
                             container=Container.MP4)
    args = _video_args("libx264", settings, 500)
    check("libx264 带 -preset veryslow",
          "-preset" in args and "veryslow" in args, str(args[:6]))
    vp9 = _video_args("libvpx-vp9", settings, 500)
    check("VP9 把 veryslow 映射为 cpu-used 0",
          vp9[:4] == ["-c:v", "libvpx-vp9", "-cpu-used", "0"], str(vp9[:5]))
    check("NVENC 把 veryslow 映射为 p7",
          _speed_args("h264_nvenc", "veryslow") == ["-preset", "p7"],
          str(_speed_args("h264_nvenc", "veryslow")))

    soft = {"libx264", "libx265", "libsvtav1"}
    hw = {"h264_nvenc", "hevc_nvenc", "av1_nvenc", "av1_amf",
          "h264_qsv", "hevc_qsv", "h264_amf", "hevc_amf"}
    no_driver = _FakeEnv(soft | hw, soft)              # 编了但没设备/驱动过旧

    # 模拟 Windows 的 NVENC / AMF 候选，无需特定系统或显卡。
    with patch("app.core.presets._platform_key", return_value="win"):
        print("\n[AV1 双厂商：NVIDIA NVENC + AMD AMF]")
        # AV1 现在有两家硬件：顺序必须先 NVENC 后 AMF。
        # 🔴 顺序错会让 A+N 双卡机器挑到没做过质量校准的那家。
        check("AV1 候选里 NVENC 排在 AMF 前面",
              hw_candidates("auto_hw_av1")[:2] == ["av1_nvenc", "av1_amf"],
              str(hw_candidates("auto_hw_av1")))
        check("AV1 两家都有中文标签",
              HW_ENCODER_LABEL.get("av1_nvenc") == "NVIDIA NVENC"
              and HW_ENCODER_LABEL.get("av1_amf") == "AMD AMF",
              f"{HW_ENCODER_LABEL.get('av1_nvenc')} / {HW_ENCODER_LABEL.get('av1_amf')}")

        # 只有 A 卡的机器：NVENC 编了但不能用 → 必须挑中 av1_amf，不能报「本机不可用」
        amd_only = _FakeEnv(soft | {"av1_nvenc", "av1_amf"},
                            soft | {"av1_amf"})
        check("纯 A 卡机器挑中 av1_amf",
              resolve_hw_encoder("auto_hw_av1", amd_only) == "av1_amf",
              str(resolve_hw_encoder("auto_hw_av1", amd_only)))
        ok_amd, _ = codec_available("auto_hw_av1", amd_only)
        check("纯 A 卡机器：AV1 硬件项显示为可用", ok_amd)

        # 只有 N 卡的机器：顺序不被打乱
        nv_only = _FakeEnv(soft | {"av1_nvenc", "av1_amf"},
                           soft | {"av1_nvenc"})
        check("纯 N 卡机器挑中 av1_nvenc",
              resolve_hw_encoder("auto_hw_av1", nv_only) == "av1_nvenc",
              str(resolve_hw_encoder("auto_hw_av1", nv_only)))

        # 两家都不能用：resolve 回退到 libsvtav1（保持"选 AV1 就还是 AV1"）
        check("两家都不行 → 回退 libsvtav1（不是 libx264）",
              resolve_codec("auto_hw_av1", no_driver) == "libsvtav1",
              resolve_codec("auto_hw_av1", no_driver))

        # A 卡失败原因的文案不能说成 NVIDIA —— 纯 A 卡用户没有 N 卡
        amd_fail = _FakeEnv(soft | {"av1_nvenc", "av1_amf"}, soft,
                            reasons={
                                "av1_nvenc": "NVIDIA 驱动过旧（需要 610.00 或更新），"
                                             "升级显卡驱动后即可用",
                                "av1_amf": "这块 AMD 显卡不支持 AV1 硬件编码"
                                           "（需要 RDNA3 及更新的型号）",
                            })
        why_amd = hw_unusable_reason("auto_hw_av1", amd_fail)
        check("A 卡机器报的是 AMD 的原因，不是 NVIDIA 的",
              "AMD" in why_amd and "NVIDIA" not in why_amd, why_amd)

    print("\n[AV1 的 QP 量程：两家都是 0~255]")
    # AV1 量化刻度比 H.264 平得多，钳到 51 会让体积修正循环撞墙
    check("av1_amf 的 QP 上限是 255", qp_max("av1_amf") == 255, str(qp_max("av1_amf")))
    check("av1_nvenc 的 QP 上限是 255", qp_max("av1_nvenc") == 255)
    check("h264_amf 的 QP 上限仍是 51", qp_max("h264_amf") == 51)
    check("av1_amf 支持固定 QP", can_cqp("av1_amf"))
    check("av1_amf 的 QP 参数走 AMF 写法",
          cqp_args("av1_amf", 100) == ["-rc", "cqp", "-qp_i", "100", "-qp_p", "100"],
          str(cqp_args("av1_amf", 100)))
    check("av1_amf 的 QP 会被钳到 255",
          cqp_args("av1_amf", 300)[3] == "255", str(cqp_args("av1_amf", 300)))
    check("av1_amf 不会被钳到 51（那是 H.264 的量程）",
          cqp_args("av1_amf", 100)[3] == "100", str(cqp_args("av1_amf", 100)))
    check("h264_amf 仍钳到 51",
          cqp_args("h264_amf", 300)[3] == "51", str(cqp_args("h264_amf", 300)))

    print("\n[AV1 AMF 的失败原因要说人话]")
    # 实测本机（AMD Radeon 核显 / 驱动 32.0.11024.2）就是这个错误
    amf_err = ("[av1_amf @ 0x1] CreateComponent(AMFVideoEncoderHW_AV1) "
               "failed with error 30")
    why_amf = _probe_failure_reason(amf_err)
    check("点名是显卡不支持 AV1（不是「驱动没装好」）",
          "不支持 AV1" in why_amf, why_amf)
    check("给出 RDNA3 这个具体门槛", "RDNA3" in why_amf, why_amf)
    check("给出了可用的替代方案", "软件编码" in why_amf or "H.265" in why_amf,
          why_amf)

    print("\n" + "=" * 60)
    print(f"通过 {len(PASS)} 项，失败 {len(FAIL)} 项")
    if FAIL:
        print("失败项：", ", ".join(FAIL))
    return 1 if FAIL else 0


if __name__ == "__main__":
    raise SystemExit(main())
