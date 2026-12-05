import { api, esc, openFilePicker, refreshCapabilities, refreshSettings, state, toast } from "../api.js";

function renderEnvironment(env) {
  const envStatus = env?.ready ? "ffmpeg 已就绪"
    : env?.startup_error ? "ffmpeg 无法启动" : "未找到 ffmpeg";
  const envDetail = env?.version || env?.startup_error;
  return `
    <div class="hint-box ${env?.ready ? "ok" : "danger"}">
      <div><strong>${envStatus}</strong></div>
      ${envDetail ? `<div class="muted mono">${esc(envDetail)}</div>` : ""}
      <div class="muted mono" style="margin-top:4px;">ffmpeg: ${esc(env?.ffmpeg || "—")} | ffprobe: ${esc(env?.ffprobe || "未找到（将使用 ffmpeg -i 兜底）")}</div>
      <div class="muted mono" style="margin-top:2px;">NAS 挂载根目录: ${esc(env?.media_root || "—")}</div>
    </div>
  `;
}

export async function renderSettings(root, { applyTheme } = {}) {
  if (!state.settings) await refreshSettings();
  const cfg = state.settings;

  root.innerHTML = `
    <div class="page-header">
      <div>
        <h1>功能设置</h1>
        <p>FFmpeg 环境、NAS 输出偏好、任务并发与自定义预设管理</p>
      </div>
      <button class="btn btn-primary" id="set-save-btn">保存设置</button>
    </div>

    <div class="card">
      <div class="card-title">
        <span>FFmpeg 运行环境</span>
        <button class="btn btn-secondary btn-sm" id="set-refresh-env">重新检测</button>
      </div>
      <div id="set-env-info">${renderEnvironment(state.env)}</div>
      <div class="grid-2">
        <label class="field">
          <span>自定义 ffmpeg 路径（留空 = 自动检测）</span>
          <input type="text" id="set-ffmpeg" class="input mono" value="${esc(cfg.ffmpeg_path)}" placeholder="/usr/bin/ffmpeg" />
        </label>
        <label class="field">
          <span>自定义 ffprobe 路径（留空 = 自动检测）</span>
          <input type="text" id="set-ffprobe" class="input mono" value="${esc(cfg.ffprobe_path)}" placeholder="/usr/bin/ffprobe" />
        </label>
      </div>
    </div>

    <div class="card">
      <div class="card-title">NAS 输出与文件名规则</div>
      <div class="grid-2">
        <label class="field">
          <span>默认输出位置</span>
          <select id="set-out-mode">
            <option value="source" ${cfg.output_mode === "source" ? "selected" : ""}>与源文件同目录（推荐 NAS 就地归档）</option>
            <option value="custom" ${cfg.output_mode === "custom" ? "selected" : ""}>始终输出到指定 NAS 目录</option>
          </select>
        </label>
        <div class="field">
          <span>指定输出目录</span>
          <div class="row-gap" style="flex-wrap:nowrap;">
            <input type="text" id="set-out-dir" class="input mono" value="${esc(cfg.output_dir)}" ${cfg.output_mode !== "custom" ? "disabled" : ""} placeholder="/media/output" />
            <button class="btn btn-secondary btn-sm" id="set-pick-outdir" ${cfg.output_mode !== "custom" ? "disabled" : ""}>浏览</button>
          </div>
        </div>
        <label class="field">
          <span>输出文件名后缀（可选，如 _压缩）</span>
          <input type="text" id="set-suffix" class="input" value="${esc(cfg.filename_suffix)}" placeholder="留空表示不加后缀（同名自动加 _1）" />
        </label>
        <div class="checkbox-group">
          <label class="checkbox-row">
            <input type="checkbox" id="set-clean" ${cfg.filename_clean ? "checked" : ""} />
            <span>按 Jellyfin 规范清洗文件名（去掉 [EZTVx.to]、-poke 等发布组标记）</span>
          </label>
          <label class="checkbox-row">
            <input type="checkbox" id="set-overwrite" ${cfg.overwrite ? "checked" : ""} />
            <span>允许覆盖同名已有文件（关闭时自动追加 _1 / _2）</span>
          </label>
        </div>
      </div>
    </div>

    <div class="card">
      <div class="card-title">性能与外观</div>
      <div class="grid-3">
        <label class="field">
          <span>同时运行任务数（并发度）</span>
          <select id="set-concurrency">
            ${[1, 2, 3, 4, 6, 8].map((n) => `<option value="${n}" ${Number(cfg.concurrency) === n ? "selected" : ""}>${n} 个并发</option>`).join("")}
          </select>
        </label>
        <label class="field">
          <span>界面主题</span>
          <select id="set-theme">
            <option value="system">跟随系统设置</option>
            <option value="light" ${cfg.theme === "light" ? "selected" : ""}>浅色主题</option>
            <option value="dark" ${cfg.theme === "dark" ? "selected" : ""}>深色主题</option>
          </select>
        </label>
        <div class="checkbox-group">
          <label class="checkbox-row">
            <input type="checkbox" id="set-bg" ${cfg.background_mode ? "checked" : ""} />
            <span>后台低优先级运行 (nice +10，不抢占 NAS 其它服务)</span>
          </label>
        </div>
      </div>
    </div>

    <div class="card">
      <div class="card-title"><span>自定义预设备份与迁移（共 <span id="set-preset-count">${(cfg.custom_presets || []).length}</span> 条）</span></div>
      <div class="row-gap">
        <a class="btn btn-secondary btn-sm" href="/api/presets/export" download="xiaowan-presets.json">导出预设 JSON</a>
        <label class="btn btn-secondary btn-sm" style="cursor:pointer;">
          导入预设 JSON
          <input type="file" id="set-import-file" accept=".json,application/json" class="hidden" />
        </label>
      </div>
    </div>
  `;

  const themeSelect = root.querySelector("#set-theme");
  themeSelect.onchange = () => applyTheme?.(themeSelect.value);
  const envInfo = root.querySelector("#set-env-info");
  const presetCount = root.querySelector("#set-preset-count");

  document.getElementById("set-out-mode").onchange = (e) => {
    const isCustom = e.target.value === "custom";
    document.getElementById("set-out-dir").disabled = !isCustom;
    document.getElementById("set-pick-outdir").disabled = !isCustom;
  };

  document.getElementById("set-pick-outdir").onclick = async () => {
    const picked = await openFilePicker({ title: "选择默认输出目录", kind: "dir", pickDir: true, multiple: false });
    if (picked?.length) {
      document.getElementById("set-out-dir").value = picked[0];
    }
  };

  document.getElementById("set-refresh-env").onclick = async () => {
    try {
      await api("/api/settings/refresh_env", { method: "POST" });
      await refreshCapabilities();
      await refreshSettings();
      envInfo.innerHTML = renderEnvironment(state.env);
      toast("已重新检测 FFmpeg 环境与硬件编码器", "ok");
    } catch (err) {
      toast(err.message, "err");
    }
  };

  const saveButton = root.querySelector("#set-save-btn");
  saveButton.onclick = async () => {
    saveButton.disabled = true;
    try {
      const payload = {
        ffmpeg_path: document.getElementById("set-ffmpeg").value.trim(),
        ffprobe_path: document.getElementById("set-ffprobe").value.trim(),
        output_mode: document.getElementById("set-out-mode").value,
        output_dir: document.getElementById("set-out-dir").value.trim(),
        filename_suffix: document.getElementById("set-suffix").value,
        filename_clean: document.getElementById("set-clean").checked,
        overwrite: document.getElementById("set-overwrite").checked,
        concurrency: Number(document.getElementById("set-concurrency").value),
        background_mode: document.getElementById("set-bg").checked,
        theme: themeSelect.value,
      };
      const res = await api("/api/settings", { method: "PUT", body: payload });
      state.settings = res.config;
      state.env = res.env;
      if (state.currentPage !== "settings") applyTheme?.(res.config.theme);
      envInfo.innerHTML = renderEnvironment(state.env);
      await refreshCapabilities();
      toast("设置已保存", "ok");
    } catch (err) {
      toast(err.message, "err");
    } finally {
      saveButton.disabled = false;
    }
  };

  document.getElementById("set-import-file").onchange = async (e) => {
    const file = e.target.files?.[0];
    if (!file) return;
    try {
      const text = await file.text();
      const json = JSON.parse(text);
      const res = await api("/api/presets/import", { method: "POST", body: { payload: json } });
      await refreshCapabilities();
      await refreshSettings();
      presetCount.textContent = (state.settings.custom_presets || []).length;
      e.target.value = "";
      toast(`成功导入 ${res.imported} 条自定义预设${res.errors?.length ? `（跳过 ${res.errors.length} 条）` : ""}`, "ok");
    } catch (err) {
      toast(`导入失败：${err.message}`, "err");
    }
  };
}
