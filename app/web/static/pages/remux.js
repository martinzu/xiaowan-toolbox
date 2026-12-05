import { api, esc, openFilePicker, probePaths, renderFileTable, state, toast } from "../api.js";

const local = {
  paths: [],
  container: "mp4",
  audioCodec: "copy",
  audioBitrate: 192,
  audioSampleRate: 0,
  audioChannels: 0,
  audioTracks: null, // null = 全部，或 number[]
  subtitleTracks: null,
  defaultAudio: null,
  defaultSubtitle: null,
  embedSubtitles: false,
  defaultExternalSubtitle: false,
  externalSubtitleLanguage: "",
  faststart: true,
  coverMode: "none", // none | auto | fallback | drop
  fallbackCover: "",
  extraAudio: "",
  extraAudioReplace: true,
  extraAudioFill: "loop",
  extraAudioLang: "",
};

function initTracksFromFirstFile() {
  if (!local.paths.length) {
    local.audioTracks = null;
    local.subtitleTracks = null;
    return;
  }
  const info = state.probeCache.get(local.paths[0]);
  if (!info || !info.ok) return;
  // 封装接口按音轨和字幕各自的顺序选轨，label 仍显示文件内的流编号。
  if (local.audioTracks === null) {
    local.audioTracks = info.audios.map((_, index) => index);
    const defA = info.audios.findIndex((a) => a.is_default);
    local.defaultAudio = defA >= 0 ? defA : (local.audioTracks[0] ?? null);
  }
  if (local.subtitleTracks === null) {
    local.subtitleTracks = info.subtitles.map((_, index) => index);
    const defS = info.subtitles.findIndex((s) => s.is_default);
    local.defaultSubtitle = defS >= 0 ? defS : null;
  }
}

export async function renderRemux(root, { goQueue } = {}) {
  const caps = state.capabilities;
  if (!caps) return;
  initTracksFromFirstFile();

  const firstInfo = local.paths.length ? state.probeCache.get(local.paths[0]) : null;
  const contMeta = caps.remux_containers.find((c) => c.key === local.container);
  const coverLevel = contMeta?.cover_support || "none";
  const isCopyAudio = local.audioCodec === "copy";
  const reencodingAac = local.audioCodec === "aac" && local.audioTracks?.length &&
    local.audioTracks.every((index) => firstInfo?.audios[index]?.codec_name === "aac");

  root.innerHTML = `
    <div class="page-header">
      <div>
        <h1>封装混流</h1>
        <p>MP4 / MKV / MOV / WebM 无损换壳、精确选轨与默认轨、音轨转码、外挂字幕、封面写入与引入外部音轨</p>
      </div>
    </div>

    <div class="card">
      <div class="card-title">
        <span>待封装文件（${local.paths.length}）</span>
        <div class="row-gap">
          <button class="btn btn-secondary btn-sm" id="rmx-add-btn">+ 从 NAS 添加视频</button>
          <button class="btn btn-ghost btn-sm" id="rmx-clear-btn" ${local.paths.length ? "" : "disabled"}>清空</button>
        </div>
      </div>
      <div id="rmx-file-table"></div>
    </div>

    <div class="card">
      <div class="card-title">容器与常规选项</div>
      <div class="grid-3">
        <label class="field">
          <span>目标容器</span>
          <select id="rmx-container">
            ${caps.remux_containers.map((c) => `<option value="${esc(c.key)}" ${local.container === c.key ? "selected" : ""}>${esc(c.name)} — ${esc(c.desc)}</option>`).join("")}
          </select>
        </label>
        <div class="checkbox-group checkbox-group-wide">
          <label class="checkbox-row">
            <input type="checkbox" id="rmx-embed-sub" ${local.embedSubtitles ? "checked" : ""} />
            <span>自动嵌入同目录外挂字幕 (.srt/.ass/.vtt)</span>
          </label>
          <label class="checkbox-row">
            <input type="checkbox" id="rmx-default-external-sub" ${local.defaultExternalSubtitle ? "checked" : ""} ${local.embedSubtitles ? "" : "disabled"} />
            <span>优先将第一条外挂字幕设为默认</span>
          </label>
          <label class="checkbox-row">
            <input type="checkbox" id="rmx-faststart" ${local.faststart ? "checked" : ""} ${local.container !== "mp4" ? "disabled" : ""} />
            <span>MP4 Web 秒开 (faststart)</span>
          </label>
        </div>
      </div>
      <div class="grid-3">
        <label class="field">
          <span>未标记的外挂字幕语言</span>
          <select id="rmx-external-sub-lang" ${local.embedSubtitles ? "" : "disabled"}>
            <option value="" ${local.externalSubtitleLanguage === "" ? "selected" : ""}>不指定</option>
            <option value="chi" ${local.externalSubtitleLanguage === "chi" ? "selected" : ""}>Chinese（中文）</option>
            <option value="eng" ${local.externalSubtitleLanguage === "eng" ? "selected" : ""}>English（英语）</option>
          </select>
        </label>
      </div>
    </div>

    <div class="grid-2">
      <div class="card">
        <div class="card-title">音轨选择与音频处理</div>
        ${firstInfo?.audios?.length ? `
          <div style="display:flex;flex-direction:column;gap:6px;">
            ${firstInfo.audios.map((a, index) => {
              const checked = !local.audioTracks || local.audioTracks.includes(index);
              const isDef = local.defaultAudio === index;
              return `
                <div class="row-between" style="padding:4px 0;border-bottom:1px solid var(--border);">
                  <label class="checkbox-row">
                    <input type="checkbox" class="rmx-aud-chk" value="${index}" ${checked ? "checked" : ""} />
                    <span>${esc(a.label)}</span>
                  </label>
                  <label class="checkbox-row muted">
                    <input type="radio" name="rmx-def-aud" value="${index}" ${isDef ? "checked" : ""} ${!checked ? "disabled" : ""} />
                    <span>默认轨</span>
                  </label>
                </div>
              `;
            }).join("")}
          </div>
        ` : `<div class="muted">添加文件后可在此精确勾选要保留的音轨并指定默认轨（批量未展开时保留全部音轨）</div>`}

        <div class="grid-2">
          <label class="field">
            <span>音轨编码</span>
            <select id="rmx-aud-codec">
              <option value="copy" ${local.audioCodec === "copy" ? "selected" : ""}>直接复制（不重编码）</option>
              <option value="aac" ${local.audioCodec === "aac" ? "selected" : ""}>AAC</option>
              <option value="libmp3lame" ${local.audioCodec === "libmp3lame" ? "selected" : ""}>MP3</option>
              <option value="libopus" ${local.audioCodec === "libopus" ? "selected" : ""}>Opus</option>
              <option value="flac" ${local.audioCodec === "flac" ? "selected" : ""}>FLAC（无损）</option>
            </select>
          </label>
          <label class="field">
            <span>音轨码率</span>
            <select id="rmx-aud-br" ${isCopyAudio || local.audioCodec === "flac" ? "disabled" : ""}>
              ${["96", "128", "192", "256", "320"].map((b) => `<option value="${b}" ${Number(local.audioBitrate) === Number(b) ? "selected" : ""}>${b} kbps</option>`).join("")}
            </select>
          </label>
          <label class="field">
            <span>采样率</span>
            <select id="rmx-aud-sr" ${isCopyAudio ? "disabled" : ""}>
              ${caps.sample_rates.map((r) => `<option value="${r.value}" ${local.audioSampleRate === r.value ? "selected" : ""}>${esc(r.label)}</option>`).join("")}
            </select>
          </label>
          <label class="field">
            <span>声道</span>
            <select id="rmx-aud-ch" ${isCopyAudio ? "disabled" : ""}>
              ${caps.channel_options.map((c) => `<option value="${c.value}" ${local.audioChannels === c.value ? "selected" : ""}>${esc(c.label)}</option>`).join("")}
            </select>
          </label>
        </div>
        ${reencodingAac ? `<div class="hint-box">所选音轨已经是 AAC。只调整字幕时，音轨编码可选「直接复制」。</div>` : ""}
      </div>

      <div class="card">
        <div class="card-title">内嵌字幕轨挑选</div>
        ${firstInfo?.subtitles?.length ? `
          <div style="display:flex;flex-direction:column;gap:6px;">
            ${firstInfo.subtitles.map((s, index) => {
              const incompatible = !s.is_text && local.container !== "mkv";
              const checked = !incompatible && (!local.subtitleTracks || local.subtitleTracks.includes(index));
              const isDef = local.defaultSubtitle === index;
              return `
                <div class="row-between" style="padding:4px 0;border-bottom:1px solid var(--border);">
                  <label class="checkbox-row ${incompatible ? "muted" : ""}">
                    <input type="checkbox" class="rmx-sub-chk" value="${index}" ${checked ? "checked" : ""} ${incompatible ? "disabled" : ""} />
                    <span>${esc(s.label)}${incompatible ? "（图形字幕无法封装进此容器，需选 MKV）" : ""}</span>
                  </label>
                  <label class="checkbox-row muted">
                    <input type="radio" name="rmx-def-sub" value="${index}" ${isDef ? "checked" : ""} ${!checked ? "disabled" : ""} />
                    <span>默认轨</span>
                  </label>
                </div>
              `;
            }).join("")}
          </div>
        ` : `<div class="muted">当前文件没有内嵌字幕轨（或尚未添加文件）</div>`}

        <div class="card-title" style="margin-top:8px;">添加封面</div>
        <div class="grid-2">
          <label class="field">
            <span>封面策略</span>
            <select id="rmx-cover-mode" ${coverLevel === "none" ? "disabled" : ""}>
              <option value="none" ${local.coverMode === "none" ? "selected" : ""}>不改动原封面</option>
              <option value="auto" ${local.coverMode === "auto" ? "selected" : ""}>自动匹配同名图片（兜底指定图）</option>
              <option value="fallback" ${local.coverMode === "fallback" ? "selected" : ""}>全部使用指定封面图片</option>
              <option value="drop" ${local.coverMode === "drop" ? "selected" : ""}>清除原有封面</option>
            </select>
          </label>
          <div class="field">
            <span>指定 / 兜底封面图片</span>
            <div class="row-gap" style="flex-wrap:nowrap;">
              <input type="text" class="input" readonly value="${esc(local.fallbackCover)}" placeholder="未指定" />
              <button class="btn btn-secondary btn-sm" id="rmx-pick-cover" ${coverLevel === "none" ? "disabled" : ""}>浏览</button>
            </div>
          </div>
        </div>
        ${coverLevel === "none" ? `<div class="hint-box warn">${local.container.toUpperCase()} 容器不支持写入封面（仅 MP4 完整支持、MKV 支持播放器附件）</div>` : ""}
        ${coverLevel === "player" ? `<div class="hint-box">MKV 仅支持挂为附件（播放器可见，文件管理器缩略图不变；MP4 可写入 covr 原子）</div>` : ""}
      </div>
    </div>

    <div class="card">
      <div class="card-title">引入外部音频（可选，如替换配音 / 混入背景音乐）</div>
      <div class="grid-4">
        <div class="field" style="grid-column: span 2;">
          <span>外部音频路径（NAS 文件）</span>
          <div class="row-gap" style="flex-wrap:nowrap;">
            <input type="text" class="input" readonly value="${esc(local.extraAudio)}" placeholder="不引入外部音频" />
            <button class="btn btn-secondary btn-sm" id="rmx-pick-extra-aud">选择</button>
            ${local.extraAudio ? `<button class="btn btn-ghost btn-sm" id="rmx-clr-extra-aud">清除</button>` : ""}
          </div>
        </div>
        <label class="field">
          <span>插入方式</span>
          <select id="rmx-extra-mode" ${!local.extraAudio ? "disabled" : ""}>
            <option value="replace" ${local.extraAudioReplace ? "selected" : ""}>替换原有音轨</option>
            <option value="append" ${!local.extraAudioReplace ? "selected" : ""}>追加为新音轨</option>
          </select>
        </label>
        <label class="field">
          <span>时长对齐方式</span>
          <select id="rmx-extra-fill" ${!local.extraAudio ? "disabled" : ""}>
            <option value="loop" ${local.extraAudioFill === "loop" ? "selected" : ""}>不足时循环</option>
            <option value="pad" ${local.extraAudioFill === "pad" ? "selected" : ""}>不足时补静音</option>
            <option value="trim" ${local.extraAudioFill === "trim" ? "selected" : ""}>直接截断</option>
            <option value="stretch" ${local.extraAudioFill === "stretch" ? "selected" : ""}>等比变速对齐</option>
          </select>
        </label>
      </div>
    </div>

    <div class="action-bar">
      <div class="muted">视频流默认直接 copy（秒级封装，画质零损失）</div>
      <button class="btn btn-primary" id="rmx-submit-btn" ${!local.paths.length ? "disabled" : ""}>开始封装并加入队列</button>
    </div>
  `;

  renderFileTable(document.getElementById("rmx-file-table"), local.paths, {
    onRemove: (idx) => {
      local.paths.splice(idx, 1);
      if (idx === 0) {
        local.audioTracks = null;
        local.subtitleTracks = null;
      }
      renderRemux(root, { goQueue });
    },
  });

  document.getElementById("rmx-add-btn").onclick = async () => {
    const picked = await openFilePicker({ title: "选择待封装媒体文件", kind: "video", multiple: true });
    if (picked?.length) {
      const wasEmpty = local.paths.length === 0;
      for (const p of picked) if (!local.paths.includes(p)) local.paths.push(p);
      await probePaths(local.paths);
      if (wasEmpty) {
        local.audioTracks = null;
        local.subtitleTracks = null;
        initTracksFromFirstFile();
      }
      renderRemux(root, { goQueue });
    }
  };

  document.getElementById("rmx-clear-btn").onclick = () => {
    local.paths = [];
    local.audioTracks = null;
    local.subtitleTracks = null;
    renderRemux(root, { goQueue });
  };

  document.getElementById("rmx-container").onchange = (e) => { local.container = e.target.value; renderRemux(root, { goQueue }); };
  const defaultExternalSubtitle = document.getElementById("rmx-default-external-sub");
  const externalSubtitleLanguage = document.getElementById("rmx-external-sub-lang");
  document.getElementById("rmx-embed-sub").onchange = (e) => {
    local.embedSubtitles = e.target.checked;
    defaultExternalSubtitle.disabled = !local.embedSubtitles;
    externalSubtitleLanguage.disabled = !local.embedSubtitles;
  };
  defaultExternalSubtitle.onchange = (e) => { local.defaultExternalSubtitle = e.target.checked; };
  externalSubtitleLanguage.onchange = (e) => { local.externalSubtitleLanguage = e.target.value; };
  document.getElementById("rmx-faststart").onchange = (e) => { local.faststart = e.target.checked; };
  document.getElementById("rmx-aud-codec").onchange = (e) => { local.audioCodec = e.target.value; renderRemux(root, { goQueue }); };
  document.getElementById("rmx-aud-br").onchange = (e) => { local.audioBitrate = Number(e.target.value); };
  document.getElementById("rmx-aud-sr").onchange = (e) => { local.audioSampleRate = Number(e.target.value); };
  document.getElementById("rmx-aud-ch").onchange = (e) => { local.audioChannels = Number(e.target.value); };

  root.querySelectorAll(".rmx-aud-chk").forEach((chk) => {
    chk.onchange = () => {
      local.audioTracks = Array.from(root.querySelectorAll(".rmx-aud-chk:checked")).map((c) => Number(c.value));
      if (local.defaultAudio !== null && !local.audioTracks.includes(local.defaultAudio)) {
        local.defaultAudio = local.audioTracks[0] ?? null;
      }
      renderRemux(root, { goQueue });
    };
  });
  root.querySelectorAll('input[name="rmx-def-aud"]').forEach((r) => {
    r.onchange = () => { local.defaultAudio = Number(r.value); };
  });

  root.querySelectorAll(".rmx-sub-chk").forEach((chk) => {
    chk.onchange = () => {
      local.subtitleTracks = Array.from(root.querySelectorAll(".rmx-sub-chk:checked")).map((c) => Number(c.value));
      if (local.defaultSubtitle !== null && !local.subtitleTracks.includes(local.defaultSubtitle)) {
        local.defaultSubtitle = null;
      }
      renderRemux(root, { goQueue });
    };
  });
  root.querySelectorAll('input[name="rmx-def-sub"]').forEach((r) => {
    r.onchange = () => { local.defaultSubtitle = Number(r.value); };
  });

  document.getElementById("rmx-cover-mode").onchange = (e) => { local.coverMode = e.target.value; };
  document.getElementById("rmx-pick-cover").onclick = async () => {
    const picked = await openFilePicker({ title: "选择封面图片", kind: "image", multiple: false });
    if (picked?.length) {
      local.fallbackCover = picked[0];
      if (local.coverMode === "none") local.coverMode = "fallback";
      renderRemux(root, { goQueue });
    }
  };
  document.getElementById("rmx-pick-extra-aud").onclick = async () => {
    const picked = await openFilePicker({ title: "选择外部音频文件", kind: "audio", multiple: false });
    if (picked?.length) {
      local.extraAudio = picked[0];
      renderRemux(root, { goQueue });
    }
  };
  document.getElementById("rmx-clr-extra-aud")?.addEventListener("click", () => {
    local.extraAudio = "";
    renderRemux(root, { goQueue });
  });
  document.getElementById("rmx-extra-mode").onchange = (e) => { local.extraAudioReplace = e.target.value === "replace"; };
  document.getElementById("rmx-extra-fill").onchange = (e) => { local.extraAudioFill = e.target.value; };

  document.getElementById("rmx-submit-btn").onclick = async () => {
    try {
      const subtitleTracks = local.subtitleTracks?.filter((index) =>
        local.container === "mkv" || firstInfo?.subtitles[index]?.is_text
      ) ?? null;
      const body = {
        paths: local.paths,
        container: local.container,
        audio_mode: "all",
        audio_codec: local.audioCodec,
        audio_bitrate_kbps: local.audioBitrate,
        audio_sample_rate: local.audioSampleRate,
        audio_channels: local.audioChannels,
        embed_subtitles: local.embedSubtitles,
        default_external_subtitle: local.embedSubtitles && local.defaultExternalSubtitle,
        external_subtitle_language: local.embedSubtitles ? local.externalSubtitleLanguage : "",
        faststart: local.faststart,
        auto_cover: local.coverMode === "auto",
        fallback_cover: (local.coverMode === "auto" || local.coverMode === "fallback") ? local.fallbackCover : "",
        drop_source_cover: local.coverMode === "drop",
        extra_audio: local.extraAudio,
        extra_audio_replace: local.extraAudioReplace,
        extra_audio_fill: local.extraAudioFill,
        audio_tracks: local.audioTracks,
        subtitle_tracks: subtitleTracks,
        default_audio: local.defaultAudio,
        default_subtitle: subtitleTracks?.includes(local.defaultSubtitle) ? local.defaultSubtitle : null,
      };
      const res = await api("/api/remux/submit", { method: "POST", body });
      toast(`已加入 ${res.created.length} 个封装任务`, "ok");
      goQueue?.();
    } catch (err) {
      toast(err.message, "err");
    }
  };
}
