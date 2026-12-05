import { api, esc, openFilePicker, probePaths, refreshCapabilities, renderFileTable, state, toast } from "../api.js";

const local = {
  tab: "preset", // preset | size
  paths: [],
  activePresetKey: "balanced",
  settings: null,
  // 按文件大小页签参数
  sizeTargetVal: 50,
  sizeUnit: "mb", // kb | mb | gb
  sizeCodec: "libx264",
  sizeContainer: "mp4",
  sizePreset: "medium",
  sizeScaleHeight: 0,
  sizePixFmt: "",
  sizeAudioMode: "aac",
  sizeAudioBitrate: 128,
  sizePolicy: "strict",
  sizeAllowAudioShrink: true,
  sizeFillTarget: false,
  sizeUseCaseNote: "",
  sampleSeconds: 20,
  estimateData: null,
};

function defaultSettingsFromCaps() {
  const caps = state.capabilities;
  if (!caps) return null;
  const prefKey = state.settings?.last_preset || "balanced";
  const all = [...caps.presets, ...caps.custom_presets];
  const found = all.find((p) => p.key === prefKey) || caps.presets[1] || caps.presets[0];
  local.activePresetKey = found.key;
  return structuredClone(found.video);
}

function targetMb() {
  const val = Number(local.sizeTargetVal) || 0;
  if (local.sizeUnit === "kb") return val / 1024;
  if (local.sizeUnit === "gb") return val * 1024;
  return val;
}

export async function renderCompress(root, { goQueue } = {}) {
  const caps = state.capabilities;
  if (!caps) {
    root.innerHTML = `<div class="card">正在加载编码器能力…</div>`;
    return;
  }
  if (!local.settings) {
    local.settings = defaultSettingsFromCaps();
  }
  if (state.pendingCompressPaths.length) {
    for (const p of state.pendingCompressPaths) {
      if (!local.paths.includes(p)) local.paths.push(p);
    }
    state.pendingCompressPaths = [];
    await probePaths(local.paths);
  }

  const allPresets = [...caps.presets, ...caps.custom_presets];
  const activePreset = allPresets.find((p) => p.key === local.activePresetKey);
  const s = local.settings;
  const activeCodecMeta = caps.codecs.find((c) => c.key === s.codec);

  root.innerHTML = `
    <div class="page-header">
      <div>
        <h1>视频压缩</h1>
        <p>支持 H.264 / H.265 / AV1 软硬编、自定义预设、严格目标体积及中间段试压</p>
      </div>
      <div class="tabs">
        <button class="tab-btn ${local.tab === "preset" ? "active" : ""}" data-tab="preset">按常用预设</button>
        <button class="tab-btn ${local.tab === "size" ? "active" : ""}" data-tab="size">按文件大小</button>
      </div>
    </div>

    <div class="card">
      <div class="card-title">
        <span>待压缩文件（${local.paths.length}）</span>
        <div class="row-gap">
          <button class="btn btn-secondary btn-sm" id="cmp-add-btn">+ 从 NAS 添加文件</button>
          <button class="btn btn-ghost btn-sm" id="cmp-clear-btn" ${local.paths.length ? "" : "disabled"}>清空列表</button>
        </div>
      </div>
      <div id="cmp-file-table"></div>
    </div>

    ${local.tab === "preset" ? renderPresetTab(caps, allPresets, activePreset, s, activeCodecMeta) : renderSizeTab(caps)}

    <div class="action-bar">
      <div id="cmp-estimate-box" class="muted">选择文件后实时估算输出体积与可行性</div>
      <div class="row-gap action-controls">
        <select id="cmp-sample-sec" style="width:auto;" aria-label="试压时长">
          ${caps.sample_seconds_options.map((sec) => `<option value="${sec}" ${local.sampleSeconds === sec ? "selected" : ""}>试压 ${sec} 秒</option>`).join("")}
        </select>
        <button class="btn btn-secondary" id="cmp-sample-btn" ${!local.paths.length ? "disabled" : ""}>试压一段看效果</button>
        <button class="btn btn-primary" id="cmp-start-btn" ${!local.paths.length ? "disabled" : ""}>开始压缩并加入队列</button>
      </div>
    </div>
  `;

  renderFileTable(document.getElementById("cmp-file-table"), local.paths, {
    onRemove: (idx) => {
      local.paths.splice(idx, 1);
      renderCompress(root, { goQueue });
    },
  });

  root.querySelectorAll("[data-tab]").forEach((btn) => {
    btn.onclick = () => {
      local.tab = btn.dataset.tab;
      local.estimateData = null;
      renderCompress(root, { goQueue });
    };
  });

  document.getElementById("cmp-add-btn").onclick = async () => {
    const picked = await openFilePicker({ title: "选择要压缩的视频", kind: "video", multiple: true });
    if (picked && picked.length) {
      for (const p of picked) if (!local.paths.includes(p)) local.paths.push(p);
      await probePaths(local.paths);
      renderCompress(root, { goQueue });
    }
  };

  document.getElementById("cmp-clear-btn").onclick = () => {
    local.paths = [];
    local.estimateData = null;
    renderCompress(root, { goQueue });
  };

  document.getElementById("cmp-sample-sec").onchange = (e) => {
    local.sampleSeconds = Number(e.target.value);
  };

  if (local.tab === "preset") {
    bindPresetTabEvents(root, caps, allPresets, activePreset, { goQueue });
  } else {
    bindSizeTabEvents(root, caps, { goQueue });
  }

  document.getElementById("cmp-sample-btn").onclick = () => submitCompress(local.sampleSeconds, goQueue);
  document.getElementById("cmp-start-btn").onclick = () => submitCompress(0, goQueue);

  updateEstimate();
}

function renderPresetTab(caps, allPresets, activePreset, s, activeCodecMeta) {
  const isCustom = activePreset?.is_custom;
  const isCopy = s.codec === "copy";
  const isWebm = s.container === "webm";
  // VAAPI / QSV 没有 CRF（只有固定 QP）。这里把「恒定质量 CRF」置灰，
  // 避免用户选出「界面说 CRF、实际跑 QP」的矛盾组合。
  const crfBlocked = activeCodecMeta ? activeCodecMeta.crf_supported === false : false;
  const crfReason = activeCodecMeta?.crf_reason || "";
  return `
    <div class="card">
      <div class="card-title">
        <span>一键预设（点击套用，下方可微调）</span>
        <div class="row-gap">
          ${isCustom ? `<button class="btn btn-secondary btn-sm" id="cmp-update-preset">更新此预设</button>` : ""}
          ${isCustom ? `<button class="btn btn-danger btn-sm" id="cmp-del-preset">删除预设</button>` : ""}
          <button class="btn btn-secondary btn-sm" id="cmp-save-preset">+ 存为自定义预设</button>
        </div>
      </div>
      <div class="preset-grid">
        ${allPresets.map((p) => `
          <button class="preset-chip ${p.key === local.activePresetKey ? "active" : ""}" data-preset="${esc(p.key)}">
            <div class="preset-chip-head">
              <span class="preset-chip-name">${esc(p.name)}</span>
              <span class="preset-tag">${esc(p.tagline)}</span>
            </div>
            <div class="preset-chip-desc">${esc(p.detail)}</div>
          </button>
        `).join("")}
      </div>
    </div>

    <div class="card">
      <div class="card-title">编码参数</div>
      <div class="grid-3">
        <label class="field">
          <span>视频编码器</span>
          <select id="p-codec">
            ${caps.codecs.map((c) => `
              <option value="${esc(c.key)}" ${s.codec === c.key ? "selected" : ""} ${!c.available ? "disabled" : ""}>
                ${esc(c.label)}
              </option>
            `).join("")}
          </select>
        </label>
        <label class="field">
          <span>码率控制</span>
          <select id="p-rate-mode" ${isCopy || isWebm ? "disabled" : ""}>
            <option value="crf" ${s.rate_mode === "crf" ? "selected" : ""} ${crfBlocked ? "disabled" : ""}>恒定质量 CRF（推荐）${crfBlocked ? "（当前编码器不支持）" : ""}</option>
            <option value="bitrate" ${s.rate_mode === "bitrate" ? "selected" : ""}>指定视频码率 (kbps)</option>
            <option value="2pass" ${s.rate_mode === "2pass" ? "selected" : ""}>两遍编码 (2-pass ABR)</option>
          </select>
        </label>
        ${s.rate_mode === "crf" && !crfBlocked ? `
          <label class="field">
            <span>质量值 CRF（越小画质越好）：<strong id="p-crf-val">${s.crf}</strong></span>
            <input type="range" id="p-crf" min="10" max="45" step="0.5" value="${s.crf}" ${isCopy ? "disabled" : ""} />
          </label>
        ` : `
          <label class="field">
            <span>目标视频码率 (kbps)</span>
            <input type="number" id="p-bitrate" class="input" min="100" max="100000" step="100" value="${s.bitrate_kbps}" ${isCopy ? "disabled" : ""} />
          </label>
        `}
        ${crfBlocked ? `<div class="hint-box" style="grid-column:1/-1;">${esc(crfReason)}</div>` : ""}

        <label class="field">
          <span>编码速度档</span>
          <select id="p-preset" ${isCopy || !activeCodecMeta?.speed_supported ? "disabled" : ""}>
            ${caps.x264_presets.map((pr) => `<option value="${esc(pr)}" ${s.preset === pr ? "selected" : ""}>${esc(pr)}</option>`).join("")}
          </select>
        </label>
        <label class="field">
          <span>画面优化 Tune</span>
          <select id="p-tune" ${isCopy || !activeCodecMeta?.tune_supported ? "disabled" : ""}>
            ${caps.tune_options.map((t) => `<option value="${esc(t.key)}" ${s.tune === t.key ? "selected" : ""}>${esc(t.label)}</option>`).join("")}
          </select>
        </label>
        <label class="field">
          <span>色深</span>
          <select id="p-pixfmt" ${isCopy ? "disabled" : ""}>
            ${caps.pix_fmt_options.map((px) => `
              <option value="${esc(px.key)}" ${s.pix_fmt === px.key ? "selected" : ""} ${px.key && !activeCodecMeta?.ten_bit_supported ? "disabled" : ""}>
                ${esc(px.label)}${px.key && !activeCodecMeta?.ten_bit_supported ? "（当前编码器不支持）" : ""}
              </option>
            `).join("")}
          </select>
        </label>

        <label class="field">
          <span>缩放分辨率</span>
          <select id="p-scale" ${isCopy ? "disabled" : ""}>
            ${caps.scale_options.map((sc) => `<option value="${sc.value}" ${s.scale_height === sc.value ? "selected" : ""}>${esc(sc.label)}</option>`).join("")}
          </select>
        </label>
        <label class="field">
          <span>目标帧率</span>
          <select id="p-fps" ${isCopy ? "disabled" : ""}>
            ${caps.fps_options.map((fp) => `<option value="${esc(fp.key)}" ${s.fps === fp.key ? "selected" : ""}>${esc(fp.label)}</option>`).join("")}
          </select>
        </label>
        <label class="field">
          <span>封装容器</span>
          <select id="p-container">
            ${caps.containers.map((c) => `<option value="${esc(c.key)}" ${s.container === c.key ? "selected" : ""}>${esc(c.label)}</option>`).join("")}
          </select>
        </label>

        <label class="field">
          <span>音频处理</span>
          <select id="p-audio-codec" ${isWebm ? "disabled" : ""}>
            ${caps.audio_codecs.map((a) => `<option value="${esc(a.key)}" ${s.audio_codec === a.key ? "selected" : ""}>${esc(a.label)}</option>`).join("")}
          </select>
        </label>
        <label class="field">
          <span>音频码率 (kbps)</span>
          <select id="p-audio-br" ${s.audio_codec === "copy" || s.audio_codec === "none" ? "disabled" : ""}>
            ${["64", "96", "128", "192", "256", "320"].map((b) => `<option value="${b}" ${Number(s.audio_bitrate_kbps) === Number(b) ? "selected" : ""}>${b} kbps</option>`).join("")}
          </select>
        </label>
        <div class="checkbox-group">
          <label class="checkbox-row">
            <input type="checkbox" id="p-faststart" ${s.faststart ? "checked" : ""} />
            <span>Web 秒开 (faststart)</span>
          </label>
          <label class="checkbox-row">
            <input type="checkbox" id="p-keep-meta" ${s.keep_metadata ? "checked" : ""} />
            <span>保留拍摄时间/GPS 元数据</span>
          </label>
        </div>
      </div>
      ${s.pix_fmt === "yuv420p10le" && activeCodecMeta?.ten_bit_note ? `<div class="hint-box">${esc(activeCodecMeta.ten_bit_note)}</div>` : ""}
    </div>
  `;
}

function renderSizeTab(caps) {
  return `
    <div class="card">
      <div class="card-title">
        <span>我要拿去（按用途一键配好）</span>
        <div class="row-gap">
          ${caps.use_cases.map((u) => `<button class="btn btn-secondary btn-sm" data-usecase="${esc(u.key)}">${esc(u.label)}</button>`).join("")}
        </div>
      </div>
      ${local.sizeUseCaseNote ? `<div class="hint-box">${esc(local.sizeUseCaseNote)}</div>` : ""}

      <div class="grid-3">
        <label class="field">
          <span>目标文件大小</span>
          <div class="row-gap" style="flex-wrap:nowrap;">
            <input type="number" id="sz-value" class="input" min="0.1" step="1" value="${local.sizeTargetVal}" />
            <select id="sz-unit" style="width:92px;" aria-label="体积单位">
              <option value="kb" ${local.sizeUnit === "kb" ? "selected" : ""}>KB</option>
              <option value="mb" ${local.sizeUnit === "mb" ? "selected" : ""}>MB</option>
              <option value="gb" ${local.sizeUnit === "gb" ? "selected" : ""}>GB</option>
            </select>
          </div>
        </label>

        <label class="field">
          <span>编码器</span>
          <select id="sz-codec">
            ${caps.codecs.filter((c) => c.key !== "copy").map((c) => `
              <option value="${esc(c.key)}" ${local.sizeCodec === c.key ? "selected" : ""} ${!c.available ? "disabled" : ""}>
                ${esc(c.label)}
              </option>
            `).join("")}
          </select>
        </label>

        <label class="field">
          <span>封装容器</span>
          <select id="sz-container">
            ${caps.containers.filter((c) => c.key !== "webm").map((c) => `<option value="${esc(c.key)}" ${local.sizeContainer === c.key ? "selected" : ""}>${esc(c.label)}</option>`).join("")}
          </select>
        </label>

        <label class="field">
          <span>编码速度档</span>
          <select id="sz-preset">
            ${caps.x264_presets.map((pr) => `<option value="${esc(pr)}" ${local.sizePreset === pr ? "selected" : ""}>${esc(pr)}</option>`).join("")}
          </select>
        </label>

        <label class="field">
          <span>分辨率</span>
          <select id="sz-scale">
            ${caps.scale_options.map((sc) => `<option value="${sc.value}" ${local.sizeScaleHeight === sc.value ? "selected" : ""}>${esc(sc.label)}</option>`).join("")}
          </select>
        </label>

        <label class="field">
          <span>音频处理</span>
          <select id="sz-audio">
            <option value="aac" ${local.sizeAudioMode === "aac" ? "selected" : ""}>重编码为 AAC</option>
            <option value="copy" ${local.sizeAudioMode === "copy" ? "selected" : ""}>保留原始音轨</option>
            <option value="none" ${local.sizeAudioMode === "none" ? "selected" : ""}>移除音轨</option>
          </select>
        </label>
      </div>

      <div class="row-gap" style="padding-top:4px;">
        <label class="checkbox-row">
          <input type="radio" name="sz-policy" value="strict" ${local.sizePolicy === "strict" ? "checked" : ""} />
          <span>严格不超过目标（两遍 ABR + 自动修正，保证不超标）</span>
        </label>
        <label class="checkbox-row">
          <input type="radio" name="sz-policy" value="fast" ${local.sizePolicy === "fast" ? "checked" : ""} />
          <span>快速单遍（省一半时间，超标同样会修正）</span>
        </label>
      </div>

      <div class="checkbox-group">
        <label class="checkbox-row">
          <input type="checkbox" id="sz-shrink" ${local.sizeAllowAudioShrink ? "checked" : ""} />
          <span>空间紧张时自动降低音频码率</span>
        </label>
        <label class="checkbox-row">
          <input type="checkbox" id="sz-fill" ${local.sizeFillTarget ? "checked" : ""} ${local.sizePolicy === "fast" ? "disabled" : ""} />
          <span>欠标时尽量用满目标空间</span>
        </label>
      </div>
      <div id="sz-precheck-banner"></div>
    </div>
  `;
}

function bindPresetTabEvents(root, caps, allPresets, activePreset, { goQueue }) {
  root.querySelectorAll("[data-preset]").forEach((btn) => {
    btn.onclick = () => {
      const found = allPresets.find((p) => p.key === btn.dataset.preset);
      if (found) {
        local.activePresetKey = found.key;
        local.settings = structuredClone(found.video);
        renderCompress(root, { goQueue });
      }
    };
  });

  const bind = (id, key, parse = (v) => v, rerender = false) => {
    const el = document.getElementById(id);
    if (!el) return;
    el.onchange = () => {
      local.settings[key] = parse(el.type === "checkbox" ? el.checked : el.value);
      if (rerender) renderCompress(root, { goQueue });
      else updateEstimate();
    };
  };

  bind("p-codec", "codec", (v) => v, true);
  bind("p-rate-mode", "rate_mode", (v) => v, true);
  // 兜底：编码器不支持 CRF（VAAPI / QSV）时，把已选中的 CRF 自动切到码率模式，
  // 否则界面会停在「CRF 已置灰但仍被选中」的矛盾状态。
  {
    const meta = caps.codecs.find((c) => c.key === local.settings.codec);
    if (meta && meta.crf_supported === false && local.settings.rate_mode === "crf") {
      local.settings.rate_mode = "bitrate";
      renderCompress(root, { goQueue });
      return;
    }
  }
  const crfEl = document.getElementById("p-crf");
  if (crfEl) {
    crfEl.oninput = () => {
      local.settings.crf = Number(crfEl.value);
      document.getElementById("p-crf-val").textContent = crfEl.value;
    };
    crfEl.onchange = updateEstimate;
  }
  bind("p-bitrate", "bitrate_kbps", Number);
  bind("p-preset", "preset");
  bind("p-tune", "tune");
  bind("p-pixfmt", "pix_fmt", (v) => v, true);
  bind("p-scale", "scale_height", Number);
  bind("p-fps", "fps");
  bind("p-container", "container", (v) => v, true);
  bind("p-audio-codec", "audio_codec", (v) => v, true);
  bind("p-audio-br", "audio_bitrate_kbps", Number);
  bind("p-faststart", "faststart", Boolean);
  bind("p-keep-meta", "keep_metadata", Boolean);

  document.getElementById("cmp-save-preset")?.addEventListener("click", () => {
    openSavePresetModal(local.settings, async () => {
      await refreshCapabilities();
      renderCompress(root, { goQueue });
    });
  });

  document.getElementById("cmp-update-preset")?.addEventListener("click", async () => {
    try {
      await api(`/api/presets/custom/${encodeURIComponent(activePreset.key)}`, {
        method: "PUT",
        body: { name: activePreset.name, video: local.settings },
      });
      await refreshCapabilities();
      toast("自定义预设已更新", "ok");
      renderCompress(root, { goQueue });
    } catch (err) {
      toast(err.message, "err");
    }
  });

  document.getElementById("cmp-del-preset")?.addEventListener("click", async () => {
    if (!confirm(`确定删除预设「${activePreset.name}」吗？`)) return;
    try {
      await api(`/api/presets/custom/${encodeURIComponent(activePreset.key)}`, { method: "DELETE" });
      await refreshCapabilities();
      local.settings = defaultSettingsFromCaps();
      toast("已删除预设", "ok");
      renderCompress(root, { goQueue });
    } catch (err) {
      toast(err.message, "err");
    }
  });
}

function bindSizeTabEvents(root, caps, { goQueue }) {
  root.querySelectorAll("[data-usecase]").forEach((btn) => {
    btn.onclick = () => {
      const uc = caps.use_cases.find((u) => u.key === btn.dataset.usecase);
      if (!uc) return;
      local.sizeCodec = uc.codec;
      local.sizeContainer = uc.container;
      local.sizePixFmt = uc.pix_fmt;
      local.sizeAudioMode = uc.audio;
      local.sizeUseCaseNote = uc.note;
      renderCompress(root, { goQueue });
    };
  });

  document.getElementById("sz-value").onchange = (e) => { local.sizeTargetVal = Number(e.target.value); updateEstimate(); };
  document.getElementById("sz-unit").onchange = (e) => { local.sizeUnit = e.target.value; updateEstimate(); };
  document.getElementById("sz-codec").onchange = (e) => { local.sizeCodec = e.target.value; updateEstimate(); };
  document.getElementById("sz-container").onchange = (e) => { local.sizeContainer = e.target.value; updateEstimate(); };
  document.getElementById("sz-preset").onchange = (e) => { local.sizePreset = e.target.value; };
  document.getElementById("sz-scale").onchange = (e) => { local.sizeScaleHeight = Number(e.target.value); updateEstimate(); };
  document.getElementById("sz-audio").onchange = (e) => { local.sizeAudioMode = e.target.value; updateEstimate(); };
  root.querySelectorAll('input[name="sz-policy"]').forEach((r) => {
    r.onchange = () => {
      local.sizePolicy = r.value;
      renderCompress(root, { goQueue });
    };
  });
  document.getElementById("sz-shrink").onchange = (e) => { local.sizeAllowAudioShrink = e.target.checked; updateEstimate(); };
  document.getElementById("sz-fill").onchange = (e) => { local.sizeFillTarget = e.target.checked; };
}

function buildSizeSettings() {
  return {
    codec: local.sizeCodec,
    rate_mode: "size",
    crf: 23,
    bitrate_kbps: 2000,
    preset: local.sizePreset,
    tune: "",
    profile: "",
    scale_height: local.sizeScaleHeight,
    fps: "",
    audio_codec: local.sizeAudioMode === "copy" ? "copy" : (local.sizeAudioMode === "none" ? "none" : "aac"),
    audio_bitrate_kbps: local.sizeAudioBitrate,
    audio_channels: 0,
    container: local.sizeContainer,
    faststart: true,
    pix_fmt: local.sizePixFmt,
    keep_metadata: true,
  };
}

async function updateEstimate() {
  const box = document.getElementById("cmp-estimate-box");
  const banner = document.getElementById("sz-precheck-banner");
  if (!box) return;
  if (!local.paths.length) {
    box.textContent = "请先添加需要压缩的视频文件";
    if (banner) banner.innerHTML = "";
    return;
  }
  try {
    const req = local.tab === "size"
      ? {
          path: local.paths[0],
          mode: "size",
          settings: buildSizeSettings(),
          target_size_mb: targetMb(),
          audio_mode: local.sizeAudioMode,
          allow_audio_shrink: local.sizeAllowAudioShrink,
          policy: local.sizePolicy,
        }
      : {
          path: local.paths[0],
          mode: "preset",
          settings: local.settings,
        };

    const est = await api("/api/compress/estimate", { method: "POST", body: req });
    if (est.mode === "preset") {
      box.innerHTML = `首文件预估输出：<strong>${esc(est.estimated_text)}</strong>（源文件 ${esc(est.src_size_text)}）`;
    } else {
      if (!est.ok) {
        box.innerHTML = `<span style="color:var(--danger);font-weight:600;">目标体积不可行</span>`;
        if (banner) {
          banner.innerHTML = `<div class="hint-box danger"><strong>${esc(est.reason)}</strong><br>${(est.suggestions || []).map(esc).join("<br>")}</div>`;
        }
      } else {
        box.innerHTML = `预估体积 <strong>${esc(est.expected_text)}</strong> · 视频约 ${est.video_kbps} kbps · 音频 ${est.audio_kbps} kbps`;
        if (banner) {
          const q = est.quality;
          const cls = q?.level === "bad" ? "warn" : "ok";
          banner.innerHTML = `
            <div class="hint-box ${cls}">
              <div><strong>${esc(q?.headline || "可行")}</strong> · ${esc(est.overhead_text)}</div>
              ${q?.detail ? `<div class="muted" style="margin-top:4px;">${esc(q.detail)}</div>` : ""}
              ${est.audio_warning ? `<div style="margin-top:6px;color:var(--warning);">${esc(est.audio_warning)}</div>` : ""}
            </div>
          `;
        }
      }
    }
  } catch (err) {
    box.textContent = err.message;
  }
}

async function submitCompress(sampleSeconds, goQueue) {
  if (!local.paths.length) return;
  try {
    const body = local.tab === "size"
      ? {
          paths: local.paths,
          mode: "size",
          settings: buildSizeSettings(),
          target_size_mb: targetMb(),
          audio_mode: local.sizeAudioMode,
          allow_audio_shrink: local.sizeAllowAudioShrink,
          policy: local.sizePolicy,
          fill_target: local.sizeFillTarget,
          sample_seconds: sampleSeconds,
        }
      : {
          paths: local.paths,
          mode: "preset",
          settings: local.settings,
          sample_seconds: sampleSeconds,
        };
    const res = await api("/api/compress/submit", { method: "POST", body });
    if (res.rejected?.length) {
      toast(`有 ${res.rejected.length} 个文件被拦截：${res.rejected[0].reason}`, "warn");
    }
    if (res.created?.length) {
      toast(`已加入 ${res.created.length} 个${sampleSeconds ? "试压" : "压缩"}任务`, "ok");
      goQueue?.();
    }
  } catch (err) {
    toast(err.message, "err");
  }
}

function openSavePresetModal(video, onSaved) {
  const modal = document.getElementById("preset-modal");
  const input = document.getElementById("custom-preset-name");
  const preview = document.getElementById("custom-preset-preview");
  input.value = "";
  preview.textContent = `${video.codec} · ${video.rate_mode === "crf" ? `CRF ${video.crf}` : `${video.bitrate_kbps}k`} · ${video.container.toUpperCase()}`;
  modal.classList.remove("hidden");
  input.focus();

  const close = () => modal.classList.add("hidden");
  document.getElementById("preset-modal-close").onclick = close;
  document.getElementById("preset-modal-cancel").onclick = close;
  document.getElementById("preset-modal-save").onclick = async () => {
    const name = input.value.trim();
    if (!name) return toast("请输入预设名称", "warn");
    try {
      await api("/api/presets/custom", { method: "POST", body: { name, video } });
      close();
      toast(`已保存预设「${name}」`, "ok");
      await onSaved?.();
    } catch (err) {
      toast(err.message, "err");
    }
  };
}
