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
import { enhanceSelects } from "./select.js";

const systemTheme = window.matchMedia("(prefers-color-scheme: dark)");
let themePreference = "system";

function applyTheme(theme) {
  themePreference = theme;
  const mode = theme === "dark" || (theme !== "light" && systemTheme.matches) ? "dark" : "light";
  document.documentElement.dataset.theme = mode;
}

applyTheme(themePreference);
systemTheme.addEventListener("change", () => applyTheme(themePreference));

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
  if (state.currentPage === "settings" && page !== "settings") {
    applyTheme(state.settings?.theme ?? "system");
  }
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
  // 页面渲染是异步的（部分页面先 await 探测/能力），等它落定后再升级下拉，
  // 否则会把"正在加载…"占位内容当成最终 DOM。
  Promise.resolve().then(() => enhanceSelects(root));
}

// 页面内部重渲染（切页签、换编码器、换容器…）会整块重写 innerHTML，
// 新生成的 <select> 没人升级，就会出现"有的下拉是自定义样式、有的是系统原生白底弹层"。
// 这里统一收口：只要 #page-root 子树有新增节点，就补跑一次 enhanceSelects
// （函数本身幂等，已升级的节点带 data-ui-select 会被跳过）。
function watchSelects() {
  const root = document.getElementById("page-root");
  if (!root || typeof MutationObserver === "undefined") return;
  let queued = false;
  const observer = new MutationObserver(() => {
    if (queued) return;
    queued = true;
    // 合并同一轮渲染里的多次 DOM 变更，避免每个节点都跑一遍
    Promise.resolve().then(() => {
      queued = false;
      enhanceSelects(root);
    });
  });
  observer.observe(root, { childList: true, subtree: true });
}

async function bootstrap() {
  initFilePickerModal();
  // 先挂观察器：之后任何页面内部重渲染生成的下拉都会被自动升级
  watchSelects();

  document.querySelectorAll(".nav-item").forEach((btn) => {
    btn.onclick = () => navigate(btn.dataset.page);
  });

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
    applyTheme(state.settings?.theme ?? "system");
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
