#!/usr/bin/env python3
"""窗口宽度自适应测试：FlowLayout 换行 + 屏幕宽度上限。

钉的是用户实测报上来的事故（2026-11-29）：
    笔记本 1366×768 系统缩放 125% → 逻辑宽度只有 1093px，
    软件窗口"横幅过大"几乎占满整屏、"无法调整边缘"、
    拖角落时界面闪跳。

根因链（实测确认）：
    队列页操作条 8 个控件横排在 QHBoxLayout 里，最小宽度 752px
    → 页面 minimumSizeHint 860px
    → 主窗口 minimumWidth 1084px
    → 1093 逻辑宽度下只剩 9px，等于贴死

两条修复：
  1. 操作条改用 FlowLayout —— minimumSize() 只取**单个最宽子项**，
     放不下就换行，宽度不再成为窗口下限
  2. _fit_to_content() 给需要宽度加上**屏幕可用宽度上限**，
     且每次都直接 setMinimumWidth（不能只增不减，否则换小屏降不下来）
"""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from PySide6.QtWidgets import QApplication, QPushButton, QWidget  # noqa: E402

from app.context import AppContext  # noqa: E402
from app.ui.main_window import MainWindow, NAV_ITEMS  # noqa: E402
from app.ui.style import apply_theme  # noqa: E402
from app.ui.widgets import FlowLayout  # noqa: E402

PASS, FAIL = [], []


def check(name: str, ok: bool, detail: str = "") -> None:
    (PASS if ok else FAIL).append(name)
    print(f"  {'✔' if ok else '✘'} {name}" + (f" —— {detail}" if detail else ""))


def main() -> int:
    app = QApplication.instance() or QApplication(sys.argv)
    apply_theme(app, "light")
    win = MainWindow(AppContext())
    win.show()
    for _ in range(25):
        app.processEvents()

    print("[1] FlowLayout 的 minimumSize 只取单个最宽子项")
    holder = QWidget()
    mini = FlowLayout(holder)
    probe_btn = QPushButton("测试按钮一二三")
    holder.show()
    for _ in range(3):
        app.processEvents()
    one = probe_btn.minimumSizeHint().width()
    for _ in range(8):
        mini.addWidget(QPushButton("测试按钮一二三"))
    for _ in range(3):
        app.processEvents()
    single = mini.minimumSize().width()
    check("单个按钮的宽度是有意义的正数", one > 20, f"{one}px")
    # 🔴 核心：8 个按钮的最小宽度应该 ≈ 1 个，不是 8 个之和
    check("8 个按钮的最小宽度 ≈ 1 个（不是求和）",
          abs(single - one) <= 4,
          f"{single}px（1 个是 {one}px，求和会是 ~{one * 8}px）")

    print("\n[2] 队列页操作条已换成 FlowLayout")
    q = win.queue_page
    # 🔴 必须先切到队列页：隐藏页不会走布局，读到的几何是最后一次布局的旧值，
    # 断言会"永远通过"（实测漏掉这一步时，把居中改回顶部对齐测试仍全绿）。
    win.go_to([n for n, _ in NAV_ITEMS].index("任务队列"))
    for _ in range(20):
        app.processEvents()
    bar = q.btn_start.parentWidget()
    lay = bar.layout()
    check("操作条布局是 FlowLayout", isinstance(lay, FlowLayout),
          type(lay).__name__)
    # 🔴 核心：队列页不能再把窗口宽度顶起来
    q_hint = q.minimumSizeHint().width()
    check("队列页最小宽度 < 500（修复前 860）", q_hint < 500, f"{q_hint}px")

    print("\n[2b] 操作条行内垂直居中（用户实测 bug，2026-11-29）")
    # 「全部完成后关机」是 QCheckBox（16px），旁边按钮 30px。
    # FlowLayout 一开始只做顶部对齐 → 勾选框比按钮高 7px，看着没对齐。
    # 修法：行内按"本行最高子项"居中。这条断言锁死。
    def center_y(w):
        return w.y() + w.height() / 2

    check("勾选框与按钮在同一水平中线",
          abs(center_y(q.chk_poweroff) - center_y(q.btn_start)) <= 1,
          f"勾选框 {center_y(q.chk_poweroff):.1f} vs "
          f"按钮 {center_y(q.btn_start):.1f}（差 "
          f"{center_y(q.chk_poweroff) - center_y(q.btn_start):.1f}px）")
    # 同一行里所有按钮的中线也必须一致
    row0 = [w for w in (q.btn_start, q.btn_pause, q.btn_cancel, q.btn_retry,
                        q.btn_clear, q.btn_clearall, q.btn_open)
            if w.y() == q.btn_start.y()]
    check("第一行所有按钮中线一致",
          len({round(center_y(w), 1) for w in row0}) == 1,
          str([round(center_y(w), 1) for w in row0]))

    print("\n[3] 全窗口最小宽度不再被队列页顶爆")
    min_w = win.minimumWidth()
    check("窗口最小宽度 < 1084（修复前的值）", min_w < 1084, f"{min_w}px")
    check("窗口最小宽度 ≥ 720（还有可用性下限）", min_w >= 720, f"{min_w}px")
    # 1366×768 @125% → 逻辑 1093
    check("1366×768@125% 下能放下（1093 逻辑宽）", min_w <= 1093 - 40,
          f"{min_w} <= 1053")

    print("\n[4] 屏幕宽度上限：小屏时最小宽度跟着降")
    ok_cap = True
    for fake in (1920, 1536, 1093, 1024, 900, 800):
        orig = win._available_width
        win._available_width = lambda fake=fake: fake
        win._fit_to_content()
        got = win.minimumWidth()
        win._available_width = orig
        cap = max(720, fake - 40)
        good = 720 <= got <= cap
        if not good:
            ok_cap = False
        check(f"  屏幕 {fake} → 最小宽 {got}（上限 {cap}）", good, f"{got}px")
    check("所有小屏场景都被正确钳制", ok_cap)

    print("\n[5] 上限是双向的：换回大屏要能涨回去")
    orig = win._available_width
    win._available_width = lambda: 900
    win._fit_to_content()
    small = win.minimumWidth()
    win._available_width = lambda: 1920
    win._fit_to_content()
    big = win.minimumWidth()
    win._available_width = orig
    check("小屏 900 时更窄", small < 900, f"{small}px")
    check("换回 1920 后又变宽（不是只增不减）", big > small, f"{small} → {big}")

    print("\n[6] 缩到最小尺寸不崩")
    win.resize(win.minimumWidth(), 660)
    for _ in range(20):
        app.processEvents()
    check("能缩到最小尺寸", win.width() == win.minimumWidth(), f"{win.width()}px")
    check("缩到最小后仍可操作（没崩）", win.isVisible())

    print("\n" + "=" * 56)
    print(f"通过 {len(PASS)} 项，失败 {len(FAIL)} 项")
    for n in FAIL:
        print(f"  失败：{n}")
    win.close()
    return 0 if not FAIL else 1


if __name__ == "__main__":
    raise SystemExit(main())