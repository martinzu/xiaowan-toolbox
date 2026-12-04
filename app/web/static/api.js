// 前端共享 API、WebSocket 实时状态与 NAS 文件选择弹窗

export const state = {
  capabilities: null,
  settings: null,
  env: null,
  queue: { paused: false, running: 0, waiting: 0, total: 0, tasks: [] },
  probeCache: new Map(), // path -> formatted MediaInfo payload
  listeners: new Set(),
  currentPage: "compress",
  // 跨页传递文件（如媒体信息页 -> 拿去压缩）
  pendingCompressPaths: [],
};

export function subscribe(fn) {
  state.listeners.add(fn);
  return () => state.listeners.delete(fn);
}

export function notify(event = "state", detail = null) {
  for (const fn of state.listeners) {
    try {
      fn(event, detail);
    } catch (e) {
      console.error(e);
    }
  }
}

export function esc(str) {
  return String(str ?? "")
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;");
}

export function toast(msg, level = "info") {
  const box = document.getElementById("toast-container");
  if (!box) return;
  const el = document.createElement("div");
  el.className = `toast ${level}`;
  el.textContent = msg;
  box.appendChild(el);
  setTimeout(() => el.remove(), 4200);
}

export async function api(url, options = {}) {
  const opts = {
    headers: { "Content-Type": "application/json", ...(options.headers || {}) },
    ...options,
  };
  if (opts.body && typeof opts.body !== "string") {
    opts.body = JSON.stringify(opts.body);
  }
  const res = await fetch(url, opts);
  const data = await res.json().catch(() => ({}));
  if (!res.ok) {
    throw new Error(data.detail || `请求失败 (${res.status})`);
  }
  return data;
}

export async function refreshCapabilities() {
  const caps = await api("/api/capabilities");
  state.capabilities = caps;
  state.env = caps.env;
  notify("capabilities", caps);
  return caps;
}

export async function refreshSettings() {
  const res = await api("/api/settings");
  state.settings = res.config;
  state.env = res.env;
  notify("settings", res);
  return res;
}

export async function probePaths(paths) {
  const missing = paths.filter((p) => !state.probeCache.has(p));
  if (missing.length > 0) {
    const res = await api("/api/probe", {
      method: "POST",
      body: { paths: missing },
    });
    for (const item of res.items || []) {
      state.probeCache.set(item.path, item);
    }
  }
  return paths.map((p) => state.probeCache.get(p)).filter(Boolean);
}

// ---------------------------------------------------------------------------
// WebSocket 实时订阅
// ---------------------------------------------------------------------------
let ws = null;
export function connectWS() {
  const proto = location.protocol === "https:" ? "wss:" : "ws:";
  ws = new WebSocket(`${proto}//${location.host}/ws`);
  ws.onmessage = (ev) => {
    try {
      const msg = JSON.parse(ev.data);
      if (msg.type === "snapshot") {
        state.env = msg.env;
        state.queue = msg.queue;
        notify("env");
        notify("queue");
      } else if (msg.type === "task_added") {
        state.queue.tasks.push(msg.task);
        recountQueue();
        notify("queue");
      } else if (msg.type === "task_updated") {
        const idx = state.queue.tasks.findIndex((t) => t.id === msg.task.id);
        if (idx >= 0) state.queue.tasks[idx] = msg.task;
        else state.queue.tasks.push(msg.task);
        recountQueue();
        notify("queue");
      } else if (msg.type === "task_removed") {
        state.queue.tasks = state.queue.tasks.filter((t) => t.id !== msg.task_id);
        recountQueue();
        notify("queue");
      } else if (msg.type === "env_changed") {
        state.env = msg.env;
        refreshCapabilities();
      } else if (msg.type === "config_changed") {
        state.settings = msg.config;
        notify("settings");
      }
    } catch (e) {
      console.error(e);
    }
  };
  ws.onclose = () => {
    setTimeout(connectWS, 2500);
  };
}

function recountQueue() {
  state.queue.total = state.queue.tasks.length;
  state.queue.running = state.queue.tasks.filter((t) => t.status === "running").length;
  state.queue.waiting = state.queue.tasks.filter((t) => t.status === "waiting").length;
}

// ---------------------------------------------------------------------------
// NAS 文件浏览选择弹窗
// ---------------------------------------------------------------------------
let fsResolve = null;
let fsCurrentPath = "";
let fsSelected = new Set();
let fsOpts = {};
let fsEntries = { dirs: [], files: [], parent: "", current: "" };

export function openFilePicker({
  title = "选择 NAS 文件",
  sub = "从挂载目录中选择文件或文件夹",
  kind = "media", // all | video | audio | media | image | subtitle | dir
  multiple = true,
  pickDir = false,
  initialPath = "",
} = {}) {
  return new Promise((resolve) => {
    fsResolve = resolve;
    fsSelected = new Set();
    fsOpts = { kind, multiple, pickDir };
    fsCurrentPath = initialPath || state.env?.media_root || "";

    document.getElementById("fs-modal-title").textContent = title;
    document.getElementById("fs-modal-sub").textContent = sub;
    document.getElementById("fs-search").value = "";
    document.getElementById("fs-select-all-btn").classList.toggle("hidden", pickDir || !multiple);
    document.getElementById("fs-modal").classList.remove("hidden");
    loadFsDir(fsCurrentPath);
  });
}

async function loadFsDir(path) {
  const listEl = document.getElementById("fs-list");
  listEl.innerHTML = `<div class="muted" style="padding:20px;">加载目录中…</div>`;
  try {
    const kind = fsOpts.pickDir ? "dir" : fsOpts.kind;
    const data = await api(`/api/fs/list?path=${encodeURIComponent(path || "")}&kind=${encodeURIComponent(kind)}`);
    fsEntries = data;
    fsCurrentPath = data.current;
    renderBreadcrumbs(data.breadcrumbs);
    renderFsList();
  } catch (err) {
    listEl.innerHTML = `<div class="hint-box danger" style="margin:14px;">${esc(err.message)}</div>`;
  }
}

function renderBreadcrumbs(crumbs) {
  const el = document.getElementById("fs-breadcrumbs");
  el.innerHTML = crumbs
    .map((c, i) => `${i > 0 ? '<span class="muted">/</span>' : ""}<button class="crumb-btn" data-path="${esc(c.path)}">${esc(c.name)}</button>`)
    .join("");
  el.querySelectorAll(".crumb-btn").forEach((btn) => {
    btn.onclick = () => loadFsDir(btn.dataset.path);
  });
}

function renderFsList() {
  const listEl = document.getElementById("fs-list");
  const q = document.getElementById("fs-search").value.trim().toLowerCase();
  const rows = [];

  if (fsEntries.parent) {
    rows.push(`
      <div class="fs-row" data-nav="${esc(fsEntries.parent)}">
        <div class="fs-row-left"><span>📁</span><span class="fs-name">..（返回上级）</span></div>
        <span class="muted">目录</span>
      </div>
    `);
  }

  for (const d of fsEntries.dirs) {
    if (q && !d.name.toLowerCase().includes(q)) continue;
    const checked = fsSelected.has(d.path) ? "checked" : "";
    rows.push(`
      <div class="fs-row" data-dir="${esc(d.path)}">
        <div class="fs-row-left">
          ${fsOpts.pickDir ? `<input type="checkbox" class="fs-chk" data-path="${esc(d.path)}" ${checked} />` : ""}
          <span>📁</span>
          <span class="fs-name">${esc(d.name)}</span>
        </div>
        <div class="row-gap">
          ${!fsOpts.pickDir && fsOpts.multiple ? `<button class="btn btn-ghost btn-sm fs-add-folder" data-path="${esc(d.path)}">扫描加入</button>` : ""}
          <button class="btn btn-ghost btn-sm fs-enter" data-path="${esc(d.path)}">打开</button>
        </div>
      </div>
    `);
  }

  if (!fsOpts.pickDir) {
    for (const f of fsEntries.files) {
      if (q && !f.name.toLowerCase().includes(q)) continue;
      const checked = fsSelected.has(f.path) ? "checked" : "";
      const icon = f.kind === "video" ? "🎬" : f.kind === "audio" ? "🎵" : f.kind === "image" ? "🖼️" : "📄";
      rows.push(`
        <div class="fs-row" data-file="${esc(f.path)}">
          <div class="fs-row-left">
            <input type="checkbox" class="fs-chk" data-path="${esc(f.path)}" ${checked} />
            <span>${icon}</span>
            <span class="fs-name">${esc(f.name)}</span>
          </div>
          <span class="muted">${esc(f.size_text)}</span>
        </div>
      `);
    }
  }

  if (!rows.length) {
    rows.push(`<div class="muted" style="padding:24px;text-align:center;">当前目录没有匹配的项目</div>`);
  }
  listEl.innerHTML = rows.join("");
  updateFsCount();

  listEl.querySelectorAll("[data-nav]").forEach((row) => {
    row.onclick = () => loadFsDir(row.dataset.nav);
  });
  listEl.querySelectorAll(".fs-enter").forEach((btn) => {
    btn.onclick = (e) => {
      e.stopPropagation();
      loadFsDir(btn.dataset.path);
    };
  });
  listEl.querySelectorAll(".fs-add-folder").forEach((btn) => {
    btn.onclick = async (e) => {
      e.stopPropagation();
      try {
        const res = await api("/api/fs/collect", {
          method: "POST",
          body: { paths: [btn.dataset.path], kind: fsOpts.kind === "video" ? "video" : fsOpts.kind === "audio" ? "audio" : "media", recursive: true },
        });
        for (const f of res.files) fsSelected.add(f.path);
        updateFsCount();
        toast(`已从文件夹扫描加入 ${res.files.length} 个媒体文件`, "ok");
      } catch (err) {
        toast(err.message, "err");
      }
    };
  });

  listEl.querySelectorAll("[data-dir]").forEach((row) => {
    row.ondblclick = () => loadFsDir(row.dataset.dir);
    if (fsOpts.pickDir) {
      row.onclick = () => toggleFsSelect(row.dataset.dir);
    }
  });
  listEl.querySelectorAll("[data-file]").forEach((row) => {
    row.onclick = () => toggleFsSelect(row.dataset.file);
  });
}

function toggleFsSelect(path) {
  if (!fsOpts.multiple) {
    fsSelected.clear();
    fsSelected.add(path);
  } else if (fsSelected.has(path)) {
    fsSelected.delete(path);
  } else {
    fsSelected.add(path);
  }
  renderFsList();
}

function updateFsCount() {
  const countEl = document.getElementById("fs-selection-count");
  if (fsOpts.pickDir && fsSelected.size === 0) {
    countEl.textContent = `未勾选时将使用当前目录：${fsCurrentPath}`;
  } else {
    countEl.textContent = `已选 ${fsSelected.size} 项`;
  }
}

export function initFilePickerModal() {
  const modal = document.getElementById("fs-modal");
  const close = (result) => {
    modal.classList.add("hidden");
    if (fsResolve) {
      const fn = fsResolve;
      fsResolve = null;
      fn(result);
    }
  };

  document.getElementById("fs-close-btn").onclick = () => close(null);
  document.getElementById("fs-cancel-btn").onclick = () => close(null);
  document.getElementById("fs-confirm-btn").onclick = () => {
    if (fsOpts.pickDir && fsSelected.size === 0 && fsCurrentPath) {
      close([fsCurrentPath]);
    } else {
      close(Array.from(fsSelected));
    }
  };
  document.getElementById("fs-search").oninput = renderFsList;
  document.getElementById("fs-select-all-btn").onclick = () => {
    for (const f of fsEntries.files) fsSelected.add(f.path);
    renderFsList();
  };
  document.getElementById("fs-mkdir-btn").onclick = async () => {
    const name = prompt("请输入新文件夹名称：");
    if (!name) return;
    try {
      await api("/api/fs/mkdir", { method: "POST", body: { parent: fsCurrentPath, name } });
      await loadFsDir(fsCurrentPath);
      toast("文件夹已创建", "ok");
    } catch (err) {
      toast(err.message, "err");
    }
  };
}

// ---------------------------------------------------------------------------
// 通用文件列表渲染器
// ---------------------------------------------------------------------------
export function renderFileTable(container, paths, { onRemove, emptyText = "请点击上方按钮从 NAS 目录添加媒体文件" } = {}) {
  if (!paths.length) {
    container.innerHTML = `<div class="muted" style="padding:14px;text-align:center;">${esc(emptyText)}</div>`;
    return;
  }
  const rows = paths.map((p, idx) => {
    const info = state.probeCache.get(p);
    const name = p.split("/").pop() || p;
    const summary = info ? (info.ok ? info.summary : info.error) : "待探测";
    const dur = info?.duration_short || "—";
    const size = info?.size_human || "—";
    return `
      <tr>
        <td>
          <div style="font-weight:600;">${esc(name)}</div>
          <div class="muted mono">${esc(p)}</div>
        </td>
        <td>${esc(summary)}</td>
        <td>${esc(dur)}</td>
        <td>${esc(size)}</td>
        <td style="text-align:right;">
          <button class="btn btn-ghost btn-sm" data-rm="${idx}">移除</button>
        </td>
      </tr>
    `;
  }).join("");

  container.innerHTML = `
    <table class="file-table">
      <thead>
        <tr>
          <th>文件</th>
          <th>媒体概要</th>
          <th>时长</th>
          <th>大小</th>
          <th></th>
        </tr>
      </thead>
      <tbody>${rows}</tbody>
    </table>
  `;
  container.querySelectorAll("[data-rm]").forEach((btn) => {
    btn.onclick = () => onRemove?.(Number(btn.dataset.rm));
  });
}
