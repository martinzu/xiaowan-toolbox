import { api, esc, state, toast } from "../api.js";

const expandedLogs = new Set();

export function renderQueue(root) {
  const q = state.queue;
  const tasks = [...(q.tasks || [])].reverse(); // 最新任务放上面

  root.innerHTML = `
    <div class="page-header">
      <div>
        <h1>任务队列</h1>
        <p>运行中 ${q.running} · 等待中 ${q.waiting} · 共 ${q.total} 个任务</p>
      </div>
      <div class="row-gap">
        ${q.paused
          ? `<button class="btn btn-primary btn-sm" id="q-start">恢复派发</button>`
          : `<button class="btn btn-secondary btn-sm" id="q-pause">暂停派发新任务</button>`}
        <button class="btn btn-ghost btn-sm" id="q-clear-done">清除已完成</button>
        <button class="btn btn-danger btn-sm" id="q-clear-all" ${tasks.length ? "" : "disabled"}>清空全部</button>
      </div>
    </div>

    ${!tasks.length ? `
      <div class="card">
        <div class="muted" style="padding:36px;text-align:center;">
          队列暂无任务。前往「视频压缩 / 抽取拆分 / 声道下混 / 封装混流」提交任务后将在此实时显示进度。
        </div>
      </div>
    ` : tasks.map(renderTaskCard).join("")}
  `;

  document.getElementById("q-start")?.addEventListener("click", () => callQueue("/api/queue/start", "已恢复任务派发"));
  document.getElementById("q-pause")?.addEventListener("click", () => callQueue("/api/queue/pause", "已暂停新任务派发（运行中的会跑完）"));
  document.getElementById("q-clear-done").onclick = () => callQueue("/api/queue/clear_finished", "已清除已结束任务");
  document.getElementById("q-clear-all").onclick = async () => {
    if (!confirm("确定取消并清空全部任务吗？")) return;
    await callQueue("/api/queue/clear_all", "队列已清空");
  };

  root.querySelectorAll("[data-cancel]").forEach((b) => {
    b.onclick = () => callQueue(`/api/tasks/${b.dataset.cancel}/cancel`, "已发送取消请求");
  });
  root.querySelectorAll("[data-retry]").forEach((b) => {
    b.onclick = () => callQueue(`/api/tasks/${b.dataset.retry}/retry`, "任务已重新排队");
  });
  root.querySelectorAll("[data-del]").forEach((b) => {
    b.onclick = () => callQueue(`/api/tasks/${b.dataset.del}`, "已移除任务", "DELETE");
  });
  root.querySelectorAll("[data-log]").forEach((b) => {
    b.onclick = () => {
      const id = b.dataset.log;
      if (expandedLogs.has(id)) expandedLogs.delete(id);
      else expandedLogs.add(id);
      renderQueue(root);
    };
  });
}

function renderTaskCard(t) {
  const pct = Math.round((t.progress || 0) * 100);
  const showLog = expandedLogs.has(t.id);
  const ratioText = t.out_size && t.ratio ? ` · ${t.out_size_text}（${t.ratio_text}）` : "";
  return `
    <div class="task-card">
      <div class="row-between">
        <div>
          <span class="status-pill ${esc(t.status)}">${esc(t.status_label)}</span>
          <strong style="margin-left:6px;">${esc(t.name)}</strong>
          <span class="muted" style="margin-left:6px;">[${esc(t.kind_label)}${t.is_sample ? " · 试压" : ""}]</span>
        </div>
        <div class="row-gap">
          ${t.status === "done" && t.dst_exists ? `<a class="btn btn-secondary btn-sm" href="/api/tasks/${esc(t.id)}/download" download>下载成品</a>` : ""}
          ${t.is_active ? `<button class="btn btn-danger btn-sm" data-cancel="${esc(t.id)}">取消</button>` : ""}
          ${t.is_finished ? `<button class="btn btn-secondary btn-sm" data-retry="${esc(t.id)}">重试</button>` : ""}
          <button class="btn btn-ghost btn-sm" data-log="${esc(t.id)}">${showLog ? "收起日志" : "查看日志"}</button>
          <button class="btn btn-ghost btn-sm" data-del="${esc(t.id)}">移除</button>
        </div>
      </div>

      <div class="progress-track">
        <div class="progress-fill ${esc(t.status)}" style="width:${pct}%"></div>
      </div>

      <div class="row-between muted">
        <span>
          ${esc(t.message || "")}
          ${t.speed ? ` · 速度 ${esc(t.speed)}` : ""}
          ${t.status === "running" && t.eta >= 0 ? ` · 剩余 ${esc(t.eta_text)}` : ""}
          ${t.status === "done" ? ` · 耗时 ${esc(t.elapsed_text)}${esc(ratioText)}` : ""}
        </span>
        <span>${pct}%</span>
      </div>

      <div class="muted mono">输出：${esc(t.dst)}</div>
      ${t.error ? `<div class="hint-box danger">${esc(t.error)}</div>` : ""}
      ${showLog ? `<pre class="log-pre">${esc((t.log || []).join("\n") || "暂无日志")}</pre>` : ""}
    </div>
  `;
}

async function callQueue(url, msg, method = "POST") {
  try {
    await api(url, { method });
    if (msg) toast(msg, "ok");
    const fresh = await api("/api/tasks");
    state.queue = fresh;
  } catch (err) {
    toast(err.message, "err");
  }
}
