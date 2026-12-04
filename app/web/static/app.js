import {
  api,
  connectWS,
  initFilePickerModal,
  refreshCapabilities,
  refreshSettings,
  state,
  subscribe,
  toast,
} from "./api.js";
import { renderCompress } from "./pages/compress.js";
import { renderDownmix } from "./pages/downmix.js";
import { renderExtract } from "./pages/extract.js";
import { renderMediaInfo } from "./pages/media_info.js";
import { renderQueue } from "./pages/queue.js";
import { renderSettings } from "./pages/settings.js";
import { renderRemux } from "./pages/remux.js";

function applyTheme(theme) {
  const mode = theme === "dark" ? "dark" : "light";
  document.documentElement.setAttribute("data-theme", mode);
}

function updateSidebarEnv() {
  const dot = document.getElementById("env-dot");
  const detail = document.getElementById("env-detail");
  const env = state.env;
  if (!env) return;
  if (env.ready) {
    dot.textContent = "● ffmpeg 就绪";
    dot.className = "env-dot ok";
    const verMatch = (env.version || "").match(/ffmpeg version (\S+)/);
    const probeTxt = env.has_probe ? "ffprobe 已启用" : "ffprobe 缺失（兜底模式）";
    detail.textContent = `${probeTxt}${verMatch ? ` · ${verMatch[1]}` : ""}\n挂载根目录: ${env.media_root}`;
  } else {
    dot.textContent = env.startup_error ? "● ffmpeg 无法启动" : "● 未找到 ffmpeg";
    dot.className = "env-dot err";
    detail.textContent = "请检查容器安装或在「功能设置」指定路径";
  }
}

function updateQueueBadge() {
  const badge = document.getElementById("queue-badge");
  const active = (state.queue.running || 0) + (state.queue.waiting || 0);
  if (active > 0) {
    badge.textContent = String(active);
    badge.classList.remove("hidden");
  } else {
    badge.classList.add("hidden");
  }
}

function navigate(page) {
  state.currentPage = page;
  document.querySelectorAll(".nav-item").forEach((b) => {
    b.classList.toggle("active", b.dataset.page === page);
  });
  renderCurrentPage();
}

function renderCurrentPage() {
  const root = document.getElementById("page-root");
  const goQueue = () => navigate("queue");
  const goCompress = () => navigate("compress");

  switch (state.currentPage) {
    case "compress":
      renderCompress(root, { goQueue });
      break;
    case "extract":
      renderExtract(root, { goQueue });
      break;
    case "downmix":
      renderDownmix(root, { goQueue });
      break;
    case "remux":
      renderRemux(root, { goQueue });
      break;
    case "media_info":
      renderMediaInfo(root, { goCompress });
      break;
    case "queue":
      renderQueue(root);
      break;
    case "settings":
      renderSettings(root, { applyTheme });
      break;
  }
}

async function bootstrap() {
  initFilePickerModal();

  document.querySelectorAll(".nav-item").forEach((btn) => {
    btn.onclick = () => navigate(btn.dataset.page);
  });

  document.getElementById("theme-toggle-btn").onclick = async () => {
    const cur = document.documentElement.getAttribute("data-theme") || "light";
    const next = cur === "dark" ? "light" : "dark";
    applyTheme(next);
    try {
      const res = await api("/api/settings", { method: "PUT", body: { theme: next } });
      state.settings = res.config;
    } catch {
      // 忽略
    }
  };

  subscribe((event) => {
    if (event === "env" || event === "capabilities" || event === "settings") {
      updateSidebarEnv();
    }
    if (event === "queue") {
      updateQueueBadge();
      if (state.currentPage === "queue") {
        renderQueue(document.getElementById("page-root"));
      }
    }
  });

  try {
    await Promise.all([refreshSettings(), refreshCapabilities()]);
    applyTheme(state.settings?.theme || "light");
    const tasksRes = await api("/api/tasks");
    state.queue = tasksRes;
    updateSidebarEnv();
    updateQueueBadge();
    connectWS();
    renderCurrentPage();
  } catch (err) {
    toast(`初始化失败：${err.message}`, "err");
  }
}

bootstrap();
