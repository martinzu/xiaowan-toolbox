import { api, esc, openFilePicker, probePaths, state, toast } from "../api.js";

const local = {
  merge: false,
  paths: [],
  layout: "auto",
  mergeGuess: null, // { roles, layout_text, guessed, needs_reorder, sorted_paths }
  activePresetKey: "standard",
  settings: null,
};

function ensureSettings() {
  if (local.settings) return;
  const presets = state.capabilities?.downmix_presets || [];
  const p = presets.find((x) => x.key === local.activePresetKey) || presets[0];
  local.settings = p ? structuredClone(p.settings) : {
    target_channels: 2,
    center_gain_db: -3.0,
    surround_gain_db: -3.0,
    include_lfe: false,
    lfe_gain_db: -6.0,
    dialog_compress: false,
    normalize_loudness: false,
    loudness_lufs: -16.0,
    prevent_clip: true,
    container: "auto",
    audio_bitrate_kbps: 192,
    sample_rate: 0,
    mode_key: "standard",
  };
}

async function refreshMergeRoles() {
  if (!local.merge || !local.paths.length) {
    local.mergeGuess = null;
    return;
  }
  try {
    local.mergeGuess = await api("/api/downmix/guess_roles", {
      method: "POST",
      body: { paths: local.paths, layout: local.layout },
    });
  } catch {
    local.mergeGuess = null;
  }
}

export async function renderDownmix(root, { goQueue } = {}) {
  const caps = state.capabilities;
  if (!caps) return;
  ensureSettings();
  if (local.merge && local.paths.length && !local.mergeGuess) {
    await refreshMergeRoles();
  }

  const s = local.settings;
  root.innerHTML = `
    <div class="page-header">
      <div>
        <h1>声道下混</h1>
        <p>5.1 / 7.1 多声道转立体声 / 单声道，支持 ITU 混音矩阵、响度标准化与多单声道文件合并</p>
      </div>
      <div class="tabs">
        <button class="tab-btn ${!local.merge ? "active" : ""}" data-merge="0">单文件下混</button>
        <button class="tab-btn ${local.merge ? "active" : ""}" data-merge="1">多轨合并下混</button>
      </div>
    </div>

    <div class="card">
      <div class="card-title">
        <span>${local.merge ? `多声道单轨文件列表（${local.paths.length} 路）` : `待下混文件（${local.paths.length}）`}</span>
        <div class="row-gap">
          ${local.merge && local.mergeGuess?.needs_reorder ? `<button class="btn btn-secondary btn-sm" id="dmx-autosort-btn">按文件名自动排序</button>` : ""}
          <button class="btn btn-secondary btn-sm" id="dmx-add-btn">+ 从 NAS 添加文件</button>
          <button class="btn btn-ghost btn-sm" id="dmx-clear-btn" ${local.paths.length ? "" : "disabled"}>清空</button>
        </div>
      </div>

      ${local.merge ? `
        <div class="grid-2" style="align-items:center;">
          <label class="field">
            <span>合并声道布局</span>
            <select id="dmx-layout">
              ${caps.merge_layouts.map((l) => `<option value="${esc(l.key)}" ${local.layout === l.key ? "selected" : ""}>${esc(l.label)}</option>`).join("")}
            </select>
          </label>
          <div class="hint-box ${local.mergeGuess?.roles?.length ? "ok" : (local.paths.length ? "warn" : "")}">
            ${local.mergeGuess?.layout_text ? esc(local.mergeGuess.layout_text) : (local.paths.length ? "当前文件数与所选布局槽位数不匹配，请检查文件数量或布局" : "依次添加 FL / FR / FC / LFE / BL / BR 单声道音频，系统会自动识别声道标记")}
          </div>
        </div>
      ` : ""}

      <div id="dmx-file-table"></div>
    </div>

    <div class="card">
      <div class="card-title">下混预设</div>
      <div class="preset-grid">
        ${caps.downmix_presets.map((p) => `
          <button class="preset-chip ${p.key === local.activePresetKey ? "active" : ""}" data-dmx-preset="${esc(p.key)}">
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
      <div class="card-title">混音矩阵与响度参数</div>
      <div class="grid-3">
        <label class="field">
          <span>目标声道</span>
          <select id="dmx-ch">
            <option value="2" ${s.target_channels === 2 ? "selected" : ""}>立体声 (Stereo 2.0)</option>
            <option value="1" ${s.target_channels === 1 ? "selected" : ""}>单声道 (Mono 1.0)</option>
          </select>
        </label>
        <label class="field">
          <span>中置对白增益：<strong id="dmx-fc-v">${s.center_gain_db} dB</strong></span>
          <input type="range" id="dmx-fc" min="-12" max="6" step="0.5" value="${s.center_gain_db}" />
        </label>
        <label class="field">
          <span>环绕声道增益：<strong id="dmx-sr-v">${s.surround_gain_db} dB</strong></span>
          <input type="range" id="dmx-sr" min="-18" max="3" step="0.5" value="${s.surround_gain_db}" />
        </label>
      </div>

      <div class="grid-3">
        <div class="field" style="justify-content:center;">
          <label class="checkbox-row">
            <input type="checkbox" id="dmx-lfe-en" ${s.include_lfe ? "checked" : ""} />
            <span>混入低音炮 (LFE)</span>
          </label>
          <label class="checkbox-row">
            <input type="checkbox" id="dmx-comp" ${s.dialog_compress ? "checked" : ""} />
            <span>对白动态压缩 (压平爆音)</span>
          </label>
        </div>
        <label class="field">
          <span>低音炮增益：<strong id="dmx-lfe-v">${s.lfe_gain_db} dB</strong></span>
          <input type="range" id="dmx-lfe" min="-18" max="0" step="0.5" value="${s.lfe_gain_db}" ${s.include_lfe ? "" : "disabled"} />
        </label>
        <div class="field" style="justify-content:center;">
          <label class="checkbox-row">
            <input type="checkbox" id="dmx-norm" ${s.normalize_loudness ? "checked" : ""} />
            <span>EBU R128 响度标准化 (${s.loudness_lufs} LUFS)</span>
          </label>
          <label class="checkbox-row">
            <input type="checkbox" id="dmx-clip" ${s.prevent_clip ? "checked" : ""} />
            <span>末尾防削波限幅 (alimiter)</span>
          </label>
        </div>
      </div>

      <div class="grid-3">
        <label class="field">
          <span>输出格式</span>
          <select id="dmx-fmt">
            ${caps.downmix_formats.map((f) => `<option value="${esc(f.key)}" ${s.container === f.key ? "selected" : ""}>${esc(f.label)}</option>`).join("")}
          </select>
        </label>
        <label class="field">
          <span>音频码率</span>
          <select id="dmx-br" ${s.container === "flac" || s.container === "wav" ? "disabled" : ""}>
            ${caps.downmix_bitrates.map((b) => `<option value="${b}" ${Number(s.audio_bitrate_kbps) === Number(b) ? "selected" : ""}>${b} kbps</option>`).join("")}
          </select>
        </label>
        <label class="field">
          <span>采样率</span>
          <select id="dmx-sr-rate">
            ${caps.downmix_sample_rates.map((r) => `<option value="${r.value}" ${Number(s.sample_rate) === r.value ? "selected" : ""}>${esc(r.label)}</option>`).join("")}
          </select>
        </label>
      </div>
    </div>

    <div class="action-bar">
      <div id="dmx-est-box" class="muted">选择文件后预估输出体积</div>
      <button class="btn btn-primary" id="dmx-submit-btn" ${!local.paths.length ? "disabled" : ""}>开始下混并加入队列</button>
    </div>
  `;

  renderDownmixTable(caps, root, goQueue);

  root.querySelectorAll("[data-merge]").forEach((btn) => {
    btn.onclick = async () => {
      local.merge = btn.dataset.merge === "1";
      await refreshMergeRoles();
      renderDownmix(root, { goQueue });
    };
  });

  document.getElementById("dmx-add-btn").onclick = async () => {
    const picked = await openFilePicker({ title: "选择音视频文件", kind: local.merge ? "audio" : "media", multiple: true });
    if (picked?.length) {
      for (const p of picked) if (!local.paths.includes(p)) local.paths.push(p);
      await probePaths(local.paths);
      await refreshMergeRoles();
      renderDownmix(root, { goQueue });
    }
  };

  document.getElementById("dmx-clear-btn").onclick = () => {
    local.paths = [];
    local.mergeGuess = null;
    renderDownmix(root, { goQueue });
  };

  document.getElementById("dmx-autosort-btn")?.addEventListener("click", async () => {
    if (local.mergeGuess?.sorted_paths) {
      local.paths = local.mergeGuess.sorted_paths;
      await refreshMergeRoles();
      toast("已按文件名声道标记排序", "ok");
      renderDownmix(root, { goQueue });
    }
  });

  document.getElementById("dmx-layout")?.addEventListener("change", async (e) => {
    local.layout = e.target.value;
    await refreshMergeRoles();
    renderDownmix(root, { goQueue });
  });

  root.querySelectorAll("[data-dmx-preset]").forEach((btn) => {
    btn.onclick = () => {
      const found = caps.downmix_presets.find((p) => p.key === btn.dataset.dmxPreset);
      if (found) {
        local.activePresetKey = found.key;
        const prevContainer = s.container;
        const prevBr = s.audio_bitrate_kbps;
        local.settings = structuredClone(found.settings);
        local.settings.container = prevContainer;
        local.settings.audio_bitrate_kbps = prevBr;
        renderDownmix(root, { goQueue });
      }
    };
  });

  const bindRange = (id, key, labelId) => {
    const el = document.getElementById(id);
    if (!el) return;
    el.oninput = () => {
      s[key] = Number(el.value);
      document.getElementById(labelId).textContent = `${el.value} dB`;
    };
  };
  bindRange("dmx-fc", "center_gain_db", "dmx-fc-v");
  bindRange("dmx-sr", "surround_gain_db", "dmx-sr-v");
  bindRange("dmx-lfe", "lfe_gain_db", "dmx-lfe-v");

  document.getElementById("dmx-ch").onchange = (e) => { s.target_channels = Number(e.target.value); updateDownmixEstimate(); };
  document.getElementById("dmx-lfe-en").onchange = (e) => { s.include_lfe = e.target.checked; renderDownmix(root, { goQueue }); };
  document.getElementById("dmx-comp").onchange = (e) => { s.dialog_compress = e.target.checked; };
  document.getElementById("dmx-norm").onchange = (e) => { s.normalize_loudness = e.target.checked; };
  document.getElementById("dmx-clip").onchange = (e) => { s.prevent_clip = e.target.checked; };
  document.getElementById("dmx-fmt").onchange = (e) => { s.container = e.target.value; renderDownmix(root, { goQueue }); };
  document.getElementById("dmx-br").onchange = (e) => { s.audio_bitrate_kbps = Number(e.target.value); updateDownmixEstimate(); };
  document.getElementById("dmx-sr-rate").onchange = (e) => { s.sample_rate = Number(e.target.value); updateDownmixEstimate(); };

  document.getElementById("dmx-submit-btn").onclick = async () => {
    try {
      const body = {
        paths: local.paths,
        merge: local.merge,
        layout: local.layout,
        roles: local.merge ? (local.mergeGuess?.roles || []) : [],
        settings: local.settings,
      };
      const res = await api("/api/downmix/submit", { method: "POST", body });
      toast(`已加入 ${res.created.length} 个下混任务`, "ok");
      goQueue?.();
    } catch (err) {
      toast(err.message, "err");
    }
  };

  updateDownmixEstimate();
}

function renderDownmixTable(caps, root, goQueue) {
  const box = document.getElementById("dmx-file-table");
  if (!local.paths.length) {
    box.innerHTML = `<div class="muted" style="padding:14px;text-align:center;">请添加需要声道下混的媒体文件</div>`;
    return;
  }
  const roles = local.mergeGuess?.roles || [];
  const guessed = local.mergeGuess?.guessed || [];

  box.innerHTML = `
    <table class="file-table">
      <thead>
        <tr>
          ${local.merge ? `<th>分配槽位</th><th>文件识别</th>` : ""}
          <th>文件</th>
          <th>声道 / 概要</th>
          <th>时长</th>
          <th style="text-align:right;">操作</th>
        </tr>
      </thead>
      <tbody>
        ${local.paths.map((p, idx) => {
          const info = state.probeCache.get(p);
          const name = p.split("/").pop() || p;
          const slot = roles[idx] ? `${roles[idx]} (${caps.role_names[roles[idx]] || roles[idx]})` : "—";
          const g = guessed[idx] ? `${guessed[idx]} (${caps.role_names[guessed[idx]] || guessed[idx]})` : "未识别";
          return `
            <tr>
              ${local.merge ? `<td><strong>${esc(slot)}</strong></td><td>${esc(g)}</td>` : ""}
              <td>
                <div style="font-weight:600;">${esc(name)}</div>
                <div class="muted mono">${esc(p)}</div>
              </td>
              <td>${esc(info?.summary || "—")}</td>
              <td>${esc(info?.duration_short || "—")}</td>
              <td style="text-align:right;">
                ${local.merge ? `
                  <button class="btn btn-ghost btn-sm" data-up="${idx}" ${idx === 0 ? "disabled" : ""}>↑</button>
                  <button class="btn btn-ghost btn-sm" data-dn="${idx}" ${idx === local.paths.length - 1 ? "disabled" : ""}>↓</button>
                ` : ""}
                <button class="btn btn-ghost btn-sm" data-rm="${idx}">移除</button>
              </td>
            </tr>
          `;
        }).join("")}
      </tbody>
    </table>
  `;

  box.querySelectorAll("[data-rm]").forEach((b) => {
    b.onclick = async () => {
      local.paths.splice(Number(b.dataset.rm), 1);
      await refreshMergeRoles();
      renderDownmix(root, { goQueue });
    };
  });
  box.querySelectorAll("[data-up]").forEach((b) => {
    b.onclick = async () => {
      const i = Number(b.dataset.up);
      if (i > 0) [local.paths[i - 1], local.paths[i]] = [local.paths[i], local.paths[i - 1]];
      await refreshMergeRoles();
      renderDownmix(root, { goQueue });
    };
  });
  box.querySelectorAll("[data-dn]").forEach((b) => {
    b.onclick = async () => {
      const i = Number(b.dataset.dn);
      if (i < local.paths.length - 1) [local.paths[i + 1], local.paths[i]] = [local.paths[i], local.paths[i + 1]];
      await refreshMergeRoles();
      renderDownmix(root, { goQueue });
    };
  });
}

async function updateDownmixEstimate() {
  const box = document.getElementById("dmx-est-box");
  if (!box) return;
  if (!local.paths.length) {
    box.textContent = "选择文件后预估输出体积";
    return;
  }
  try {
    const res = await api("/api/downmix/estimate", {
      method: "POST",
      body: { paths: local.paths, merge: local.merge, settings: local.settings },
    });
    box.innerHTML = `预估输出体积：<strong>${esc(res.estimated_text)}</strong>（格式 ${esc((res.ext || "").toUpperCase())}${res.note ? ` · ${esc(res.note)}` : ""}）`;
  } catch {
    box.textContent = "无法估算";
  }
}
