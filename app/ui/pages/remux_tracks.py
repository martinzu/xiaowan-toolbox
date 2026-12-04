"""封装混流页的「音轨 / 字幕」多选下拉。

为什么不是一个普通的 QComboBox：
  · 要能多选（勾选要保留几条轨）
  · 每条轨要显示编码/声道/语言/标题，还要有禁用原因（MP4 装不下 PGS）
  · 要能指定「默认轨」——单选，且只能在已勾选的轨里选

所以面板是自绘的 QWidget 列表，不是 QListView 的模型项：
每行要放「勾选 + 序号 + 主文案 + 语言胶囊 + 默认单选」五样东西，
塞进 model/delegate 只会让代码更绕。

🔴 **状态与视图分离**（踩过两次坑之后定的）：
  选中/默认全部存在纯 Python 的 `_checked` / `_default` 里；
  `_rows` 只是当前面板的渲染视图，面板重建时整体重建、随时可以销毁。
  早期版本直接读 `row.chk.isChecked()` 当状态 —— 面板一重建行对象就被
  deleteLater 了，再读就报 "Internal C++ object already deleted"。
"""

from __future__ import annotations

from dataclasses import dataclass

from PySide6.QtCore import QEvent, QPoint, QRect, Qt, Signal
from PySide6.QtWidgets import (QApplication, QCheckBox, QFrame, QHBoxLayout,
                               QPushButton, QRadioButton, QScrollArea,
                               QVBoxLayout, QWidget)

from ..widgets import Combo, label


@dataclass
class TrackItem:
    """面板里的一行（一条音轨或一条字幕）。"""

    index: int                 # 类型内相对序号（0 开始）= ffmpeg 的 a:N / s:N
    main: str                  # "AAC · 立体声 · 48 kHz"
    meta: str = ""             # 标题 tag，如「国语」
    lang: str = ""             # 语言码，如 chi
    disabled: bool = False
    reason: str = ""           # 禁用原因，如「MP4 装不下」
    is_default: bool = False   # 源文件里带 default 标记


class _TrackRow(QWidget):
    """一行：勾选 + 序号 + 主文案 + 标题 + 语言 + 默认单选。

    **只负责显示和把点击转发出去**，不持有状态 —— 状态在 TrackCombo 里。
    """

    toggled = Signal(int, bool)        # (轨道序号, 是否勾选)
    defaultPicked = Signal(int)        # (轨道序号)

    def __init__(self, item: TrackItem, checked: bool, is_default: bool,
                 show_default: bool, parent=None):
        super().__init__(parent)
        self.item = item
        self.setObjectName("TrackRow")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        if item.disabled:
            self.setProperty("disabled", True)
        self.setCursor(Qt.CursorShape.PointingHandCursor
                       if not item.disabled else Qt.CursorShape.ForbiddenCursor)

        lay = QHBoxLayout(self)
        lay.setContentsMargins(9, 5, 9, 5)
        lay.setSpacing(8)

        self.chk = QCheckBox()
        self.chk.setFixedWidth(15)
        self.chk.setEnabled(not item.disabled)
        self.chk.setChecked(checked and not item.disabled)
        lay.addWidget(self.chk)

        num = label(str(item.index + 1), "TrackNum")
        num.setFixedWidth(14)
        lay.addWidget(num)

        text = QWidget()
        tl = QVBoxLayout(text)
        tl.setContentsMargins(0, 0, 0, 0)
        tl.setSpacing(0)
        tl.addWidget(label(item.main, "TrackMain"))
        if item.meta:
            tl.addWidget(label(item.meta, "TrackMeta"))
        lay.addWidget(text, 1)

        if item.lang:
            lay.addWidget(label(item.lang, "TrackLang"))
        else:
            spacer = QWidget()
            spacer.setFixedWidth(30)
            lay.addWidget(spacer)

        if item.disabled and item.reason:
            lay.addWidget(label(item.reason, "TrackWhy"))

        if show_default:
            cell = QWidget()
            cell.setFixedWidth(44)
            cl = QHBoxLayout(cell)
            cl.setContentsMargins(0, 0, 0, 0)
            cl.setAlignment(Qt.AlignmentFlag.AlignCenter)
            self.radio = QRadioButton()
            self.radio.setEnabled(not item.disabled and checked)
            self.radio.setChecked(is_default and not item.disabled and checked)
            cl.addWidget(self.radio)
            lay.addWidget(cell)
        else:
            self.radio = None

        if not item.disabled:
            self.chk.toggled.connect(
                lambda v: self.toggled.emit(self.item.index, v))
            if self.radio is not None:
                self.radio.clicked.connect(
                    lambda: self.defaultPicked.emit(self.item.index))

    def mousePressEvent(self, event) -> None:      # noqa: N802
        if self.item.disabled:
            return
        # 点在单选上由 QRadioButton 自己处理，别在这里抢
        if self.radio is not None and self.radio.parentWidget().geometry() \
                .contains(self.radio.mapFrom(self, event.pos())):
            super().mousePressEvent(event)
            return
        self.chk.toggle()
        event.accept()


class TrackCombo(QPushButton):
    """「全部音轨（3 条）」式的多选下拉，面板里是带默认单选的轨道列表。"""

    changed = Signal()

    PANEL_W = 360
    MAX_H = 420

    def __init__(self, noun: str, show_default: bool = True, parent=None):
        super().__init__(parent)
        self.noun = noun                  # 「音轨」/「字幕」
        self._show_default = show_default
        self._items: list[TrackItem] = []
        # ---- 状态（纯 Python，不依赖任何控件）----
        self._checked: set[int] = set()
        self._default: int | None = None
        # ---- 视图（可随时重建）----
        self._rows: list[_TrackRow] = []
        self._panel: QFrame | None = None
        self._extra_text = ""             # 面板底部的额外勾选项（外挂字幕）
        self._extra_sub = ""
        self._extra_checked = False
        self._extra_initialized = False
        self._footer = ""
        self._last_shape: tuple | None = None

        self.setObjectName("TrackCombo")
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setMinimumHeight(30)
        self.clicked.connect(self.showPopup)

    # ------------------------------------------------------------------ #
    # 数据
    # ------------------------------------------------------------------ #
    def set_items(self, items: list[TrackItem], footer: str = "") -> None:
        """替换整个列表。

        形状相同（条数 + 每条的可选性都没变）时保留用户已有的勾选/默认；
        否则重置成「全选 + 源文件的默认轨」—— 换了个文件或换了容器，
        旧选择可能已经不合法。
        """
        self._items = items
        self._footer = footer

        shape = tuple((i.index, i.disabled) for i in items)
        same = (shape == self._last_shape)
        self._last_shape = shape

        if same:
            # 只保留仍然合法（存在且可选）的勾选
            usable = {i.index for i in items if not i.disabled}
            self._checked &= usable
            if self._default is not None and self._default not in self._checked:
                self._default = None
        else:
            self._checked = {i.index for i in items if not i.disabled}
            src_default = next((i.index for i in items
                                if i.is_default and not i.disabled), None)
            self._default = src_default if src_default is not None else (
                items[0].index if items else None)

        self._ensure_default_valid()
        self._rebuild_panel()
        self._sync_text()

    def set_extra_row(self, text: str, sub: str, checked: bool = True) -> None:
        """给字幕面板加一行「自动匹配同名文件」——它不参与默认轨。

        `checked` 只在**第一次**生效（默认勾上）；之后重建面板时保留
        用户当前的勾选状态，不能因为切容器就把他取消的勾又勾回来。
        """
        self._extra_text = text
        self._extra_sub = sub
        if not self._extra_initialized:
            self._extra_checked = checked
            self._extra_initialized = True
        self._rebuild_panel()
        self._sync_text()

    # ------------------------------------------------------------------ #
    # 查询 / 设置（全部读纯 Python 状态）
    # ------------------------------------------------------------------ #
    def selected_indexes(self) -> list[int]:
        return [i.index for i in self._items
                if i.index in self._checked and not i.disabled]

    def default_index(self) -> int | None:
        return self._default

    def set_selected(self, indexes: list[int]) -> None:
        usable = {i.index for i in self._items if not i.disabled}
        self._checked = set(indexes) & usable
        self._ensure_default_valid()
        self._sync_rows()
        self._sync_text()
        # 🔴 必须发 changed：上层要据此启用/禁用「音轨编码」等控件
        # （实测漏了这行：把音轨全部取消后，音轨编码下拉还留在可用状态）
        self.changed.emit()

    def set_default(self, index: int | None) -> None:
        if index is not None and index not in self._checked:
            return
        self._default = index
        self._sync_rows()
        self._sync_text()

    def extra_checked(self) -> bool:
        return self._extra_checked

    def set_extra_checked(self, checked: bool) -> None:
        self._extra_checked = checked
        self._extra_initialized = True
        if self._extra_row is not None:
            self._extra_row.setChecked(checked)
        self._sync_text()

    def summary_text(self) -> str:
        total = len(self._items)
        picked = len(self.selected_indexes())
        if total == 0:
            base = f"无{self.noun}"
        elif picked == 0:
            base = f"不要{self.noun}"
        elif picked == total and all(not i.disabled for i in self._items):
            base = f"全部{self.noun}（{total} 条）"
        else:
            base = f"已选 {picked} 条"
        if self.noun == "字幕" and self._extra_checked:
            base += " + 同名外挂"
        return base

    def _sync_text(self) -> None:
        self.setText(f"  {self.summary_text()}")
        self.setEnabled(bool(self._items))
        if self._items:
            self.setToolTip(
                "点开勾选要保留的轨道；右侧圆圈选「默认」轨。"
                "不勾 = 不要。多个文件按「第几条」应用，缺轨的文件自动跳过。")

    # ------------------------------------------------------------------ #
    # 联动
    # ------------------------------------------------------------------ #
    # 🔴🔴 这些交互**绝对不能重建面板**！
    # 踩过的严重 bug（用户实测）：点一下复选框 → `_on_row_toggled` 调
    # `_rebuild_panel()` → 正在发出信号的 QCheckBox 和它所在的行被
    # deleteLater → Qt 在信号处理过程中把信号发出者删了。表现是
    # 「下拉菜单变成一个白色横条」或「整个面板白屏」，因为重建后面板
    # 只剩一个空壳（高度算成 14px）。
    #
    # 正确做法：交互只改 `_checked` / `_default`，再调用 `_sync_rows()`
    # 把新状态刷到**现有的**控件上。只有「换了文件 / 换了容器」这种
    # 外部数据变化才调 `_rebuild_panel()`（那时没有信号在飞）。
    def _on_row_toggled(self, index: int, checked: bool) -> None:
        if checked:
            self._checked.add(index)
        else:
            self._checked.discard(index)
        self._ensure_default_valid()
        self._sync_rows()
        self._sync_text()
        self.changed.emit()

    def _on_default_picked(self, index: int) -> None:
        # 点默认圈就等于说要这条：没勾的话顺手勾上
        self._checked.add(index)
        self._default = index
        self._sync_rows()
        self._sync_text()
        self.changed.emit()

    def _sync_rows(self) -> None:
        """把纯 Python 状态刷到现有控件上（不重建控件）。

        ⚠️ 设置 `chk.setChecked()` 会发 `toggled` → 又回到 `_on_row_toggled`。
        用 blockSignals 打断这个回环，否则每改一次状态都会触发两次信号。
        """
        for row in self._rows:
            item = row.item
            want = item.index in self._checked and not item.disabled
            row.chk.blockSignals(True)
            row.chk.setChecked(want)
            row.chk.blockSignals(False)
            if row.radio is not None:
                # 默认圈只在「这条被勾选」时可用；未勾选的轨当不了默认
                row.radio.setEnabled(not item.disabled and want)
                row.radio.blockSignals(True)
                row.radio.setChecked(item.index == self._default and want)
                row.radio.blockSignals(False)

    def _ensure_default_valid(self) -> None:
        """默认轨必须是一条已勾选、未禁用的轨；不满足时自动落到第一条。"""
        picked = self.selected_indexes()
        if self._default is not None and self._default in picked:
            return
        self._default = picked[0] if picked else None

    # ------------------------------------------------------------------ #
    # 面板
    # ------------------------------------------------------------------ #
    def _panel_height(self) -> int:
        """面板高度按**真实 sizeHint** 算，不用公式硬凑。

        🔴 踩过：原先按 "44 + 行数×44 + 脚注 34" 估，脚注长句一折行就超出，
        QVBoxLayout 会把每一行压扁（实测行高从 40 掉到 27，两行文字叠在一起）。
        这里先让布局算出真实需要的高度，再只做上限截断。
        """
        panel = self._panel
        if panel is None or panel.layout() is None:
            return 200
        panel.layout().activate()
        return min(panel.sizeHint().height(), self.MAX_H)

    def _panel_rect(self) -> QRect:
        top = self.window()
        w = min(self.PANEL_W, top.width() - 8)
        h = self._panel_height()
        origin = top.mapFromGlobal(self.mapToGlobal(QPoint(0, 0)))
        x = max(4, min(origin.x(), top.width() - w - 4))
        below = origin.y() + self.height()
        y = below if below + h <= top.height() - 4 else origin.y() - h
        y = max(4, min(y, top.height() - h - 4))
        return QRect(x, y, w, h)

    def _build_panel(self) -> None:
        panel = QFrame(self.window())
        panel.setObjectName("ComboPanel")
        panel.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        # 🔴 必须有投影：面板背景 #FFFFFF、页面背景 #FAFAFC，两者只差 2 个灰阶，
        # 没有阴影时面板"浮不起来"（实测看起来像一片空白，以为没渲染）。
        # 和 Combo 的选项面板用同一套投影参数。
        from PySide6.QtWidgets import QGraphicsDropShadowEffect
        from PySide6.QtGui import QColor

        shadow = QGraphicsDropShadowEffect(panel)
        shadow.setBlurRadius(20)
        shadow.setOffset(0, 4)
        shadow.setColor(QColor(0, 0, 0, 60))
        panel.setGraphicsEffect(shadow)
        panel.hide()
        self._panel = panel
        self._rebuild_panel()

    def _rebuild_panel(self) -> None:
        """整体重建面板内容。

        🔴 只删子控件不删布局是不行的：QFrame 上已经有 layout 时再 setLayout
        会报「Attempting to add QLayout to QFrame which already has a layout」，
        新布局**根本不生效**（面板看起来还是旧内容/空白）。必须连布局一起换。
        """
        panel = self._panel
        if panel is None:
            return
        old = panel.layout()
        if old is not None:
            while old.count():
                item = old.takeAt(0)
                w = item.widget()
                if w is not None:
                    w.setParent(None)
                    w.deleteLater()
            QWidget.setLayout(panel, None)
            old.deleteLater()
        self._rows = []

        lay = QVBoxLayout()
        lay.setContentsMargins(6, 6, 6, 6)
        lay.setSpacing(0)
        panel.setLayout(lay)

        head = QWidget()
        hl = QHBoxLayout(head)
        hl.setContentsMargins(9, 2, 9, 4)
        hl.addWidget(label(f"{self.noun} · 共 {len(self._items)} 条", "TrackHead"))
        hl.addStretch(1)
        btn_all = QPushButton("全选")
        btn_all.setObjectName("TrackLink")
        btn_all.setCursor(Qt.CursorShape.PointingHandCursor)
        btn_all.clicked.connect(self._select_all)
        btn_none = QPushButton("全不选")
        btn_none.setObjectName("TrackLink")
        btn_none.setCursor(Qt.CursorShape.PointingHandCursor)
        btn_none.clicked.connect(self._select_none)
        hl.addWidget(btn_all)
        hl.addWidget(btn_none)
        lay.addWidget(head)

        body = QWidget()
        bl = QVBoxLayout(body)
        bl.setContentsMargins(0, 0, 0, 0)
        bl.setSpacing(0)
        for item in self._items:
            row = _TrackRow(item, item.index in self._checked,
                            item.index == self._default,
                            self._show_default, body)
            row.toggled.connect(self._on_row_toggled)
            row.defaultPicked.connect(self._on_default_picked)
            self._rows.append(row)
            bl.addWidget(row)
        if self._extra_text:
            sep = QFrame()
            sep.setObjectName("HLine")
            sep.setFixedHeight(1)
            bl.addWidget(sep)
            extra = QCheckBox(f"  {self._extra_text}")
            extra.setObjectName("TrackExtra")
            extra.setChecked(self._extra_checked)
            extra.toggled.connect(self._on_extra_toggled)
            bl.addWidget(extra)
            bl.addWidget(label(f"      {self._extra_sub}", "TrackMeta"))
        if self._footer:
            bl.addWidget(label(self._footer, "TrackFoot", wrap=True))
        # 轨道多时（比如 10 条音轨）要能滚，不能把面板撑出屏幕。
        # 用 minimumHeight 让面板的 sizeHint 跟着内容走；超过 MAX_H 时
        # 由 _panel_rect 截断，滚动条这时才出现。
        body.setMinimumHeight(body.sizeHint().height())
        scroll = QScrollArea()
        scroll.setObjectName("TrackScroll")
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        scroll.setWidget(body)
        lay.addWidget(scroll, 1)

        # 面板若正开着，重建后要重新算尺寸（行数/脚注高度可能变了）
        if panel.isVisible():
            rect = self._panel_rect()
            panel.setFixedSize(rect.size())
            panel.move(rect.topLeft())

    def _select_all(self) -> None:
        self._checked = {i.index for i in self._items if not i.disabled}
        self._ensure_default_valid()
        self._sync_rows()
        self._sync_text()
        self.changed.emit()

    def _select_none(self) -> None:
        self._checked = set()
        self._ensure_default_valid()
        self._sync_rows()
        self._sync_text()
        self.changed.emit()

    def _on_extra_toggled(self, checked: bool) -> None:
        self._extra_checked = checked
        self._sync_text()
        self.changed.emit()

    # ------------------------------------------------------------------ #
    # 开关（与 Combo 同一套：面板画在主窗口里）
    # ------------------------------------------------------------------ #
    def showPopup(self) -> None:      # noqa: N802
        if not self._items:
            return
        if self._panel is not None and self._panel.isVisible():
            self.hidePopup()
            return
        if Combo._open is not None and Combo._open is not self:
            Combo._open.hidePopup()
        if self._panel is None:
            self._build_panel()
        # 尺寸/位置必须在 show 之前定好：先 show 再改几何会让布局闪一下
        rect = self._panel_rect()
        self._panel.setFixedSize(rect.size())
        self._panel.move(rect.topLeft())
        self._panel.show()
        # 🔴 raise_() 只在本父控件的子控件里排序。面板是 window() 的直接子控件，
        # 但参数卡里的 QComboBox 等子控件在**窗口的绘制顺序**里可能压在它上面
        # （实测：面板被参数卡盖住只剩一条白边）。要显式把它提到窗口所有子控件之上。
        self._panel.raise_()
        self.window().raise_()
        app = QApplication.instance()
        if app is not None:
            app.installEventFilter(self)
        Combo._open = self       # 和 Combo 共用"只有一个面板打开"的锁

    def hidePopup(self) -> None:      # noqa: N802
        if self._panel is not None and self._panel.isVisible():
            self._panel.hide()
        if Combo._open is self:
            Combo._open = None
        app = QApplication.instance()
        if app is not None:
            app.removeEventFilter(self)

    def eventFilter(self, obj, event) -> bool:      # noqa: N802
        if self._panel is None or not self._panel.isVisible():
            return False
        et = event.type()
        if et in (QEvent.Type.MouseButtonPress, QEvent.Type.Wheel):
            pos = event.globalPosition().toPoint()
            inside = (self._panel.rect().contains(
                self._panel.mapFromGlobal(pos))
                or self.rect().contains(self.mapFromGlobal(pos)))
            if not inside:
                self.hidePopup()
        elif et in (QEvent.Type.Move, QEvent.Type.Resize) and obj is self.window():
            self.hidePopup()
        return False

    def keyPressEvent(self, event) -> None:         # noqa: N802
        if self._panel is not None and self._panel.isVisible():
            if event.key() == Qt.Key.Key_Escape:
                self.hidePopup()
                return
        super().keyPressEvent(event)
