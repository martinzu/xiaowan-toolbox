import { api, esc, openFilePicker, probePaths, renderFileTable, state, toast } from "../api.js";

const local = {
  mode: "streams", // streams | audio
  paths: [],
  // path -> Set of "kind:index"
  selections: new Map(),
  formatKey: "mp3",
  bitrateKbps: 320,
  sampleRate: 0,
  channels: 0,
};

function ensureDefaultSelections(path) {
  if (local.selections.has(path)) return;
  const info = state.probeCache.get(path);
  const set = new Set();
  if (info?.audios?.length) {
    set.add(`audio:${info.audios[0].index}`);
  }
  local.selections.set(path, set);
}

export async function renderExtract(root, { goQueue } = {}) {
  const caps = state.capabilities;
  if (!caps) return;

  for (const p of local.paths) ensureDefaultSelections(p);

  root.innerHTML = `
    <div class="page-header">
      <div>
        <h1>抽取拆分</h1>
        <p>拆出画面、音轨与字幕流，或将音频转码为 MP3 / FLAC / AAC / WAV</p>
      </div>
      <div class="tabs">
        <button class="tab-btn ${local.mode === "streams" ? "active" : ""}" data-mode="streams">按流抽取</button>
        <button class="tab-btn ${local.mode === "audio" ? "active" : ""}" data-mode="audio">音频提取与转码</button>
      </div>
    </div>

    <div class="card">
      <div class="card-title">
        <span>待处理文件（${local.paths.length}）</span>
        <div class="row-gap">
          <button class="btn btn-secondary btn-sm" id="ext-add-btn">+ 从 NAS 添加文件</button>
          <button class="btn btn-ghost btn-sm" id="ext-clear-btn" ${local.paths.length ? "" : "disabled"}>清空</button>
        </div>
      </div>
      <div id="ext-files-box"></div>
    </div>

    ${local.mode === "streams" ? renderStreamsCard() : renderAudioCard(caps)}

    <div class="action-bar">
      <div class="muted">
        ${local.mode === "streams" ? "每条流单独输出。ASS / SSA 保留样式，PGS 导出 SUP，其它文本字幕导出 SRT。" : "音频输出命名与格式可在「功能设置」调整"}
      </div>
      <button class="btn btn-primary" id="ext-submit-btn" ${!local.paths.length ? "disabled" : ""}>开始抽取并加入队列</button>
    </div>
  `;

  if (local.mode === "streams") {
    renderFileTable(document.getElementById("ext-files-box"), local.paths, {
      onRemove: (idx) => {
        const [removed] = local.paths.splice(idx, 1);
        local.selections.delete(removed);
        renderExtract(root, { goQueue });
      },
    });
    bindStreamCheckboxes(root);
  } else {
    renderFileTable(document.getElementById("ext-files-box"), local.paths, {
      onRemove: (idx) => {
        local.paths.splice(idx, 1);
        renderExtract(root, { goQueue });
      },
    });
    bindAudioControls(root, caps, goQueue);
  }

  root.querySelectorAll("[data-mode]").forEach((b) => {
    b.onclick = () => {
      local.mode = b.dataset.mode;
      renderExtract(root, { goQueue });
    };
  });

  document.getElementById("ext-add-btn").onclick = async () => {
    const picked = await openFilePicker({ title: "选择媒体文件", kind: "media", multiple: true });
    if (picked?.length) {
      for (const p of picked) if (!local.paths.includes(p)) local.paths.push(p);
      await probePaths(local.paths);
      for (const p of local.paths) ensureDefaultSelections(p);
      renderExtract(root, { goQueue });
    }
  };

  document.getElementById("ext-clear-btn").onclick = () => {
    local.paths = [];
    local.selections.clear();
    renderExtract(root, { goQueue });
  };

  document.getElementById("ext-submit-btn").onclick = async () => {
    try {
      let body;
      if (local.mode === "streams") {
        const items = local.paths.map((p) => ({
          path: p,
          selections: Array.from(local.selections.get(p) || []).map((k) => {
            const [kind, idx] = k.split(":");
            return [kind, Number(idx)];
          }),
        })).filter((it) => it.selections.length > 0);
        if (!items.length) return toast("请至少勾选一条要抽取的流", "warn");
        body = { mode: "streams", items };
      } else {
        body = {
          mode: "audio",
          paths: local.paths,
          format_key: local.formatKey,
          bitrate_kbps: local.bitrateKbps,
          sample_rate: local.sampleRate,
          channels: local.channels,
        };
      }
      const res = await api("/api/extract/submit", { method: "POST", body });
      toast(`已加入 ${res.created.length} 个抽取任务`, "ok");
      goQueue?.();
    } catch (err) {
      toast(err.message, "err");
    }
  };
}

function renderStreamsCard() {
  if (!local.paths.length) {
    return `<div class="card"><div class="muted">添加文件后，此处将列出每个文件的视频/音频/字幕流供多选勾选</div></div>`;
  }
  const blocks = local.paths.map((p) => {
    const info = state.probeCache.get(p);
    const sel = local.selections.get(p) || new Set();
    if (!info || !info.ok) {
      return `<div class="hint-box warn">${esc(p)}：${esc(info?.error || "未能探测流信息")}</div>`;
    }
    const items = [];
    if (info.video) {
      items.push({ key: `video:${info.video.index}`, text: `画面 · ${info.video.label}` });
    }
    info.audios.forEach((a, i) => {
      items.push({ key: `audio:${a.index}`, text: `音轨 ${i + 1} · ${a.label}` });
    });
    info.subtitles.forEach((s, i) => {
      items.push({ key: `subtitle:${s.index}`, text: `字幕 ${i + 1} · ${s.label}${s.is_text ? "" : "（图形字幕 .sup）"}` });
    });

    return `
      <div style="border:1px solid var(--border);border-radius:var(--radius-sm);padding:12px;">
        <div style="font-weight:600;margin-bottom:8px;">${esc(info.name)}</div>
        <div class="row-gap" style="gap:14px;">
          ${items.map((it) => `
            <label class="checkbox-row">
              <input type="checkbox" class="ext-stream-chk" data-path="${esc(p)}" data-key="${esc(it.key)}" ${sel.has(it.key) ? "checked" : ""} />
              <span>${esc(it.text)}</span>
            </label>
          `).join("")}
        </div>
      </div>
    `;
  }).join("");

  return `
    <div class="card">
      <div class="card-title">选择要拆出的轨道（可多选）</div>
      ${blocks}
    </div>
  `;
}

function bindStreamCheckboxes(root) {
  root.querySelectorAll(".ext-stream-chk").forEach((chk) => {
    chk.onchange = () => {
      const p = chk.dataset.path;
      const k = chk.dataset.key;
      if (!local.selections.has(p)) local.selections.set(p, new Set());
      const set = local.selections.get(p);
      if (chk.checked) set.add(k);
      else set.delete(k);
    };
  });
}

function renderAudioCard(caps) {
  const fmt = caps.audio_formats.find((f) => f.key === local.formatKey);
  const lossless = local.formatKey === "flac" || local.formatKey === "wav" || local.formatKey === "copy";
  return `
    <div class="card">
      <div class="card-title">音频输出格式</div>
      <div class="grid-4">
        <label class="field">
          <span>目标格式</span>
          <select id="ext-fmt">
            ${caps.audio_formats.map((f) => `<option value="${esc(f.key)}" ${local.formatKey === f.key ? "selected" : ""}>${esc(f.label)}</option>`).join("")}
          </select>
        </label>
        <label class="field">
          <span>码率</span>
          <select id="ext-br" ${lossless ? "disabled" : ""}>
            ${caps.audio_bitrates.map((b) => `<option value="${b}" ${Number(local.bitrateKbps) === Number(b) ? "selected" : ""}>${b} kbps</option>`).join("")}
          </select>
        </label>
        <label class="field">
          <span>采样率</span>
          <select id="ext-sr" ${local.formatKey === "copy" ? "disabled" : ""}>
            ${caps.sample_rates.map((sr) => `<option value="${sr.value}" ${local.sampleRate === sr.value ? "selected" : ""}>${esc(sr.label)}</option>`).join("")}
          </select>
        </label>
        <label class="field">
          <span>声道</span>
          <select id="ext-ch" ${local.formatKey === "copy" ? "disabled" : ""}>
            ${caps.channel_options.map((ch) => `<option value="${ch.value}" ${local.channels === ch.value ? "selected" : ""}>${esc(ch.label)}</option>`).join("")}
          </select>
        </label>
      </div>
      ${fmt ? `<div class="muted">编码器：${esc(fmt.codec)}</div>` : ""}
    </div>
  `;
}

function bindAudioControls(root, caps, goQueue) {
  document.getElementById("ext-fmt").onchange = (e) => {
    local.formatKey = e.target.value;
    const f = caps.audio_formats.find((x) => x.key === local.formatKey);
    if (f?.default_bitrate) local.bitrateKbps = Number(f.default_bitrate);
    renderExtract(root, { goQueue });
  };
  document.getElementById("ext-br").onchange = (e) => { local.bitrateKbps = Number(e.target.value); };
  document.getElementById("ext-sr").onchange = (e) => { local.sampleRate = Number(e.target.value); };
  document.getElementById("ext-ch").onchange = (e) => { local.channels = Number(e.target.value); };
}
