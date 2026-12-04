"""封装 / 混流页（换容器、挑音轨、嵌字幕、加封面、加音频）。"""

from __future__ import annotations

from PySide6.QtCore import Signal
from PySide6.QtWidgets import (QCheckBox, QGridLayout, QHBoxLayout,
                               QSpinBox, QWidget)

from ...core.pipeline import build_remux_task
from ...core.presets import REMUX_CONTAINERS, Container, cover_support
from ...core.utils import VIDEO_EXTS, human_size
from ..widgets import Card, Combo, FileArea, FileTable, label
from .remux_audio import ExtraAudioSection
from .remux_cover import CoverSection
from .remux_tracks import TrackCombo, TrackItem
from .shared import ActionBar, OutputRow, Page, make_file_toolbar

# 图形字幕的编码名（mov_text / webvtt 都编不了，只能 MKV + copy）
BITMAP_SUB_CODECS = {"hdmv_pgs_subtitle", "dvd_subtitle", "dvb_subtitle", "xsub"}

#: 各容器对字幕的转码目标（None = 不转，原样 copy）
SUB_CODEC_FOR = {
    Container.MKV: None,
    Container.MP4: "mov_text",
    Container.MOV: "mov_text",
    Container.WEBM: "webvtt",
}
SUB_CODEC_LABEL = {
    None: "",
    "copy": "",
    "mov_text": "mov_text",
    "webvtt": "webvtt",
}

AUDIO_CODECS = [
    ("copy", "原样复制（不重编码）"),
    ("aac", "转成 AAC"),
    ("libmp3lame", "转成 MP3"),
    ("libopus", "转成 Opus"),
    ("flac", "转成 FLAC（无损）"),
    # 音频转格式从「音频提取」页搬到这里（那一页改成只做抽取拆分、不转码）。
    # 补全是为了不让老用户发现"以前能转 FLAC，现在不行了"。
    # ⚠️ 容器限制由 _CONTAINER_AUDIO 过滤：WebM 只认 Opus/Vorbis，
    #    MP4/MOV 不认 FLAC —— 选到装不下的组合时界面会退回 copy 并说明。
]

#: 需要"采样率"下拉的编码（copy 时保持原样，不给这个选项）
_AUDIO_SAMPLE_RATES = [
    (0, "保持原始采样率"),
    (48000, "48 kHz"),
    (44100, "44.1 kHz"),
    (32000, "32 kHz"),
    (22050, "22.05 kHz"),
]

_AUDIO_CHANNELS = [
    (0, "保持原始声道"),
    (2, "立体声（2 声道）"),
    (1, "单声道"),
]


def _track_main_audio(st) -> str:
    """音轨主文案：AAC · 立体声 · 48 kHz"""
    codec = (st.codec_name or "").upper().replace("AAC", "AAC")
    if codec == "EAC3":
        codec = "E-AC3"
    layout = st.channel_layout or "立体声"
    layout = {"stereo": "立体声", "mono": "单声道", "5.1(side)": "5.1",
              "5.1": "5.1", "7.1": "7.1"}.get(layout, layout)
    parts = [codec or "音频", layout]
    if st.sample_rate:
        parts.append(f"{st.sample_rate / 1000:g} kHz")
    return " · ".join(parts)


def _track_main_subtitle(st) -> str:
    """字幕主文案：ASS / PGS / DVD SUB …"""
    codec = (st.codec_name or "").lower()
    names = {
        "subrip": "SRT", "ass": "ASS", "ssa": "ASS", "webvtt": "WebVTT",
        "mov_text": "mov_text", "hdmv_pgs_subtitle": "PGS",
        "dvd_subtitle": "DVD SUB", "dvb_subtitle": "DVB SUB", "xsub": "XSUB",
    }
    return names.get(codec, codec.upper() or "字幕")


class RemuxPage(Page):
    requestQueue = Signal()

    def __init__(self, ctx, parent=None):
        super().__init__(ctx, "封装混流",
                         "换容器、挑音轨、挂字幕、加封面、加音频。默认不重新编码，速度极快、画质无损。")

        self.table = FileTable(ctx.env_provider, VIDEO_EXTS)
        area_files = FileArea(
            self.table, make_file_toolbar(self.table, VIDEO_EXTS))

        # 底部操作栏要先创建：参数区在构建过程中就会回调 _update_hint
        self.bar = ActionBar("开始封装", OutputRow(ctx))
        self.bar.button.clicked.connect(self._on_start)

        self.cover = CoverSection(ctx)
        # 告警里点「改用 MP4」直接切容器（用户不必自己去上面找那个下拉）
        self.cover.requestContainer.connect(self._switch_container)

        # 额外音频排在封面之后（顺序与 build_remux_steps 的输入序号一致：
        # 源 → 字幕 → 封面 → 额外音频）
        self.extra = ExtraAudioSection(ctx)
        self.extra.changed.connect(self._update_hint)

        # 🔴 文件区不给 stretch：加了封面卡之后整页高度会超出窗口
        # （实测 927 > 900，「开始封装」被挤出可视区）。文件表自己有
        # 140px 的下限够用了，多余空间留给参数卡和封面卡。
        # 页面外层本来就是 QScrollArea，窗口再矮也能滚动，不会切内容。
        self.root.addWidget(area_files)
        self.root.addWidget(self._build_params())
        self.root.addWidget(self.cover)
        self.root.addWidget(self.extra)
        self.root.addWidget(self.bar)
        self.root.addStretch(1)

        self.table.filesChanged.connect(self._on_files_changed)
        self.cover.changed.connect(self._update_hint)
        self._update_hint()

    def _on_files_changed(self) -> None:
        """文件变了要重建轨道列表。

        🔴 `filesChanged` 会发两次（添加时 info=None、探测完成时 info 有值），
        只判「路径变没变」会漏掉第二次 —— 抽取拆分踩过这个坑。所以每次都重建：
        条数没变时 TrackCombo 会保留用户的勾选，代价很小。
        """
        self._refresh_track_lists()
        self._update_hint()

    # ------------------------------------------------------------------ #
    def _build_params(self) -> QWidget:
        card = Card()
        card.add(label("封装选项", "SectionTitle"))

        self.cmb_container = Combo()
        for container, text, desc in REMUX_CONTAINERS:
            self.cmb_container.addItem(f"{text} —— {desc}", container.value)
        self.cmb_container.setCurrentIndex(1)  # 默认 MKV，兼容性最稳
        self.cmb_container.currentIndexChanged.connect(self._on_container_changed)

        # 音轨 / 字幕：多选下拉（点开是带「默认」单选的轨道列表）
        self.cmb_audio_tracks = TrackCombo("音轨", show_default=True)
        self.cmb_audio_tracks.changed.connect(self._on_audio_mode_changed)
        self.cmb_sub_tracks = TrackCombo("字幕", show_default=True)
        self.cmb_sub_tracks.changed.connect(self._on_track_selection_changed)

        self.cmb_audio_codec = Combo()
        for value, text in AUDIO_CODECS:
            self.cmb_audio_codec.addItem(text, value)
        self.cmb_audio_codec.currentIndexChanged.connect(self._on_audio_mode_changed)

        self.spin_audio_br = QSpinBox()
        self.spin_audio_br.setRange(32, 512)
        self.spin_audio_br.setValue(192)
        self.spin_audio_br.setMinimumWidth(80)
        # 🔴 单位不塞进数值框（suffix 会把单位画在数字右边、和光标抢位置），
        # 单独放一个灰字标签 —— 和「视频压缩」页音频那一行完全同一个写法。
        self.spin_audio_br.setSuffix("")

        audio_row = QWidget()
        al = QHBoxLayout(audio_row)
        al.setContentsMargins(0, 0, 0, 0)
        al.setSpacing(6)
        al.addWidget(self.cmb_audio_codec, 1)
        al.addWidget(self.spin_audio_br)
        al.addWidget(label("kbps", "Hint"))

        # 采样率与声道：音频转格式从「音频提取」页搬过来时补的。
        # copy 模式下这两项没意义（保持原样），由 _on_audio_mode_changed 禁用。
        self.cmb_audio_rate = Combo()
        for value, text in _AUDIO_SAMPLE_RATES:
            self.cmb_audio_rate.addItem(text, value)
        self.cmb_audio_rate.currentIndexChanged.connect(
            lambda _: self._update_hint())

        self.cmb_audio_channels = Combo()
        for value, text in _AUDIO_CHANNELS:
            self.cmb_audio_channels.addItem(text, value)
        self.cmb_audio_channels.currentIndexChanged.connect(
            lambda _: self._update_hint())

        self.chk_faststart = QCheckBox("MP4 启用 faststart（网页秒开）")
        self.chk_faststart.setChecked(True)

        grid = QGridLayout()
        grid.setHorizontalSpacing(14)
        grid.setVerticalSpacing(9)
        grid.addWidget(label("目标容器"), 0, 0)
        grid.addWidget(self.cmb_container, 0, 1)
        grid.addWidget(label("音轨"), 0, 2)
        grid.addWidget(self.cmb_audio_tracks, 0, 3)
        grid.addWidget(label("音轨编码"), 1, 0)
        grid.addWidget(audio_row, 1, 1)
        grid.addWidget(label("采样率"), 1, 2)
        grid.addWidget(self.cmb_audio_rate, 1, 3)
        grid.addWidget(label("声道"), 2, 0)
        grid.addWidget(self.cmb_audio_channels, 2, 1)
        grid.addWidget(label("字幕"), 2, 2)
        grid.addWidget(self.cmb_sub_tracks, 2, 3)
        grid.setColumnStretch(1, 1)
        grid.setColumnStretch(3, 1)

        holder = QWidget()
        holder.setLayout(grid)
        card.add(holder)
        card.add(self.chk_faststart)
        self.note = label("", "Hint")
        card.add(self.note)
        self._on_container_changed()
        return card

    # ------------------------------------------------------------------ #
    def current_container(self) -> Container:
        return Container(self.cmb_container.currentData() or "mkv")

    def _switch_container(self, container: Container) -> None:
        """从封面告警里一键切容器（不改音轨/字幕等其它设置）。"""
        idx = self.cmb_container.findData(container.value)
        if idx >= 0:
            self.cmb_container.setCurrentIndex(idx)

    def _on_container_changed(self) -> None:
        container = self.current_container()
        self.chk_faststart.setEnabled(container == Container.MP4)
        # 封面能力随容器变（MP4 双认 / MKV 只播放器认 / MOV、WebM 不支持）
        self.cover.set_container(container)
        if container == Container.WEBM:
            self.note.setText("WebM 只支持 VP9 / Opus，无法直接复制 H.264 流，"
                              "遇到失败请改用 MKV。")
        elif container == Container.MP4:
            self.note.setText("MP4 对音轨格式挑剔，若源音轨是 AC3 / DTS / Opus，"
                              "建议把「音轨编码」改成转 AAC。")
        else:
            self.note.setText("MKV 什么都能装：多音轨、多字幕、章节都会保留。")
        # 容器变了，字幕的可选范围/转码格式跟着变
        self._refresh_track_lists()
        self._update_hint()

    def _on_track_selection_changed(self) -> None:
        self._update_hint()

    def _on_audio_mode_changed(self) -> None:
        codec = self.cmb_audio_codec.currentData()
        # 「没有音轨」时编码相关控件全部禁用（没有目标可编）
        has_audio = bool(self.cmb_audio_tracks.selected_indexes())
        self.cmb_audio_codec.setEnabled(has_audio)
        # copy 时不重编码，码率/采样率/声道都没有意义 —— 显式禁用，
        # 免得用户以为改了会生效（那是最容易让人以为"设置没起作用"的坑）
        recoding = has_audio and codec != "copy"
        self.spin_audio_br.setEnabled(recoding)
        self.cmb_audio_rate.setEnabled(recoding)
        self.cmb_audio_channels.setEnabled(recoding)
        self._update_hint()

    # ------------------------------------------------------------------ #
    # 轨道列表
    # ------------------------------------------------------------------ #
    def _refresh_track_lists(self) -> None:
        """按**第一个文件**的探测结果重建两个多选下拉。

        和预估/操作栏同一口径（全站都是"按第一个文件显示"）；
        选择本身按「第几条」应用到每个文件，缺轨的自动跳过。
        """
        paths = self.table.paths
        info = self.table.info_for(paths[0]) if paths else None
        container = self.current_container()
        sub_codec = SUB_CODEC_FOR.get(container)

        if info is None:
            self.cmb_audio_tracks.set_items([], "读取文件信息中…")
            self.cmb_sub_tracks.set_items([], "读取文件信息中…")
            return

        audio_items = [
            TrackItem(index=i, main=_track_main_audio(a),
                      meta=a.title or "", lang=a.language or "",
                      is_default=a.is_default)
            for i, a in enumerate(info.audios)
        ]
        self.cmb_audio_tracks.set_items(
            audio_items,
            "勾选的音轨会全部装进同一个输出文件；"
            "「默认音轨」是单选，播放器打开时默认播它。不勾 = 不要音轨。"
            "选择按「第几条」应用到每个文件，缺轨的文件自动跳过。")

        sub_items = []
        for i, s in enumerate(info.subtitles):
            codec = (s.codec_name or "").lower()
            bitmap = codec in BITMAP_SUB_CODECS
            disabled = bitmap and container != Container.MKV
            reason = ""
            if disabled:
                reason = f"{container.value.upper()} 装不下"
            main = _track_main_subtitle(s)
            if sub_codec and not bitmap:
                main = f"{main} → {sub_codec}"
            sub_items.append(TrackItem(
                index=i, main=main, meta=s.title or "",
                lang=s.language or "", disabled=disabled, reason=reason,
                is_default=s.is_default))
        footer = ("MKV 原样复制：ASS 的特效、字体、样式全部保留。" if container == Container.MKV
                  else f"文本字幕会转成 {sub_codec}：ASS 特效、字体、定位会丢失，只保留文字和时间轴。"
                  "要保留样式请用 MKV。")
        if any(i.disabled for i in sub_items):
            footer = (f"图形字幕（PGS / DVD）是图片，{container.value.upper()} 装不下，"
                      "只能改用 MKV。" + footer)
        self.cmb_sub_tracks.set_items(sub_items, footer)
        self.cmb_sub_tracks.set_extra_row(
            "自动匹配同名文件", "每个文件各用各的（.srt / .ass / .vtt）",
            checked=True)

        # 自动取消勾选「当前容器装不下」的字幕，并在底部说明已取消
        # （不弹窗：用户只是换了个容器，不该被打断）
        bad = [i.index for i in sub_items if i.disabled]
        if bad:
            selected = [i for i in self.cmb_sub_tracks.selected_indexes()
                        if i not in bad]
            if len(selected) != len(self.cmb_sub_tracks.selected_indexes()):
                self.cmb_sub_tracks.set_selected(selected)

    def _update_hint(self) -> None:
        paths = self.table.paths
        # 先让封面卡按"这批文件到底会不会加封面"决定是否点亮 MKV 告警
        self.cover.refresh_state(paths)
        if not paths:
            self.bar.set_hint("还没有添加文件 —— 拖入视频即可")
            self.bar.button.setEnabled(False)
            return
        if not self.ctx.env.ready:
            self.bar.set_hint("未找到 ffmpeg，请到「功能设置」里指定路径", "Danger")
            self.bar.button.setEnabled(False)
            return
        self.bar.button.setEnabled(True)

        info = self.table.info_for(paths[0])
        prefix = f"共 {len(paths)} 个任务 · " if len(paths) > 1 else ""

        # 🔴 封面的结论不依赖探测结果（只看磁盘上有没有同名图），
        # 所以**不能**因为 info 还没回来就把它一起吞掉 ——
        # 文件刚拖进来的那几百毫秒里，恰恰是用户最需要看到
        # 「这个容器封面会失效」的时候。实测踩坑就发生在这个窗口。
        cover_hint = self._cover_summary(paths)
        cover_warn = ""
        support = cover_support(self.current_container())
        if cover_hint:
            if support == "player":
                cover_warn = " · ⚠️ 封面只在播放器可见，缩略图不变（换 MP4 才行）"
            elif support == "none":
                # MOV / WebM 是**完全不支持**，和 MKV 的程度不同，说法也要不同
                name = self.current_container().value.upper()
                cover_warn = f" · ⛔ {name} 装不下封面，选了也不会加"

        if not info:
            self.bar.set_hint(f"{prefix}读取文件信息中…{cover_warn}",
                              "Warn" if cover_warn else "Hint")
            return

        tracks = []
        picked_audio = self.cmb_audio_tracks.selected_indexes()
        picked_subs = self.cmb_sub_tracks.selected_indexes()
        if info.audios:
            tracks.append(f"保留 {len(picked_audio)}/{len(info.audios)} 条音轨")
        if info.subtitles:
            tracks.append(f"{len(picked_subs)}/{len(info.subtitles)} 条内嵌字幕")
        # 让额外音频卡知道源时长（用于显示"音频短/长多少"的对比）
        self.extra.set_source(info)
        detail = "、".join(tracks) if tracks else "只有视频轨"
        recode = self.cmb_audio_codec.currentData() != "copy"
        action = "不重新编码，秒级完成" if not recode else "音频需重新编码"
        # 默认轨也写进操作栏 —— 用户该在按钮旁看到"打开会先播哪条"
        default_bits = []
        da = self.cmb_audio_tracks.default_index()
        if da is not None and info.audios and da < len(info.audios):
            a = info.audios[da]
            default_bits.append(f"默认音轨 {a.title or a.language or f'第 {da + 1} 条'}")
        ds = self.cmb_sub_tracks.default_index()
        if ds is not None and info.subtitles and ds < len(info.subtitles):
            s = info.subtitles[ds]
            default_bits.append(f"默认字幕 {s.title or s.language or f'第 {ds + 1} 条'}")
        hint = f"{prefix}{detail} · 原文件 {human_size(info.size)} · {action}"
        if default_bits:
            hint += " · " + "、".join(default_bits)

        # 封面会失效时，警示顶到按钮旁边 —— 用户看的是「开始封装」，
        # 不是下面那张卡片。
        if cover_warn:
            self.bar.set_hint(hint + cover_warn, "Warn")
            return
        if cover_hint:
            hint += f" · {cover_hint}"
        # 额外音频也汇总进操作栏（它改变了输出，用户该在按钮旁看到）
        extra_hint = self.extra.summary()
        if extra_hint:
            hint += f" · {extra_hint}"
        self.bar.set_hint(hint)

    def _cover_summary(self, paths: list) -> str:
        """封面的汇总：几个同名、几个兜底、合计增加多少。

        🔴 这里不自己重新算"该用哪张"——直接问 `cover.cover_for()`，
        它和 pipeline 里的 `resolve_cover()` 是同一套规则。
        界面算一遍、后端算一遍，迟早出现"界面说加了、实际没加"。
        """
        # 🔴 注意：这里**不能**因为容器不支持就返回空 —— MOV/WebM 恰恰
        # 最需要警告（"你旁边有同名图，但这个容器加不上"）。容器能力
        # 由调用方判断该说"只在播放器可见"还是"完全加不上"。
        # 只有主开关关着时，才一个字都不提封面（用户主动选的，别啰嗦）。
        if not self.cover.enabled():
            return ""
        from ...core.ffmpeg import find_cover

        same, fallback, total_bytes = 0, 0, 0
        auto = self.cover.chk_auto.isChecked()
        for p in paths:
            # 🔴 按"来源"分桶，而不是按"路径是否等于全局封面" —— 用户完全
            # 可能把全局封面就设成与某个文件同名的图，那样两种判法会打架。
            if auto and find_cover(p) is not None:
                same += 1
                cover = find_cover(p)
            else:
                cover = self.cover.global_cover()
                if cover is not None:
                    fallback += 1
            if cover is None:
                continue
            try:
                total_bytes += cover.stat().st_size
            except OSError:
                pass
        if not same and not fallback:
            return "不加封面"
        bits = []
        if same:
            bits.append(f"{same} 个用同名图")
        if fallback:
            bits.append(f"{fallback} 个用全局封面")
        text = "封面： " + "、".join(bits)
        # 🔴 容器装不下时不能说"合计增加多少" —— 那是**不会发生**的事。
        # 说了反而让用户以为文件会变大，进而怀疑输出有问题。
        if total_bytes and cover_support(self.current_container()) != "none":
            text += f"，合计增加 {human_size(total_bytes)}"
        return text

    # ------------------------------------------------------------------ #
    def _on_start(self) -> None:
        paths = self.table.paths
        if not paths or not self.ctx.env.ready:
            return
        container = self.current_container()
        audio_codec = self.cmb_audio_codec.currentData() or "copy"
        bitrate = self.spin_audio_br.value()
        rate = int(self.cmb_audio_rate.currentData() or 0)
        channels = int(self.cmb_audio_channels.currentData() or 0)
        # 轨道选择按「第几条」应用到每个文件；缺轨的由 `-map 0:a:{i}?` 跳过
        audio_tracks = self.cmb_audio_tracks.selected_indexes()
        subtitle_tracks = self.cmb_sub_tracks.selected_indexes()
        default_audio = self.cmb_audio_tracks.default_index()
        default_subtitle = self.cmb_sub_tracks.default_index()
        embed_subs = self.cmb_sub_tracks.extra_checked()

        tasks = []
        for path in paths:
            info = self.table.info_for(path)
            tasks.append(build_remux_task(
                self.ctx, path, info, container,
                audio_codec=audio_codec,
                audio_bitrate_kbps=bitrate,
                audio_sample_rate=rate,
                audio_channels=channels,
                embed_subtitles=embed_subs,
                faststart=self.chk_faststart.isChecked(),
                auto_cover=self.cover.auto_cover(),
                fallback_cover=self.cover.global_cover(),
                extra_audio=self.extra.path(),
                extra_audio_replace=self.extra.replace_original(),
                extra_audio_fill=self.extra.fill_mode(),
                extra_audio_lang=self.extra.language_tag(),
                audio_tracks=audio_tracks,
                subtitle_tracks=subtitle_tracks,
                default_audio=default_audio,
                default_subtitle=default_subtitle,
            ))

        self.ctx.queue.add_many(tasks)
        self.table.clear_all()
        self.requestQueue.emit()
