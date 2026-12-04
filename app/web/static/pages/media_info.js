import { esc, openFilePicker, probePaths, state, toast } from "../api.js";

const local = {
  path: "",
};

function kv(label, value, mono = false) {
  if (!value) return "";
  return `
    <div class="info-kv">
      <span class="info-k">${esc(label)}</span>
      <span class="info-v ${mono ? "mono" : ""}">${esc(value)}</span>
    </div>
  `;
}

export async function renderMediaInfo(root, { goCompress } = {}) {
  const info = local.path ? state.probeCache.get(local.path) : null;

  root.innerHTML = `
    <div class="page-header">
      <div>
        <h1>媒体信息</h1>
        <p>查看视频、音频、字幕流及色彩元数据全部技术参数（只读，不改动文件）</p>
      </div>
      <div class="row-gap">
        <button class="btn btn-secondary" id="mi-pick-btn">从 NAS 选择文件</button>
        ${info?.ok ? `<button class="btn btn-secondary" id="mi-copy-btn">复制纯文本摘要</button>` : ""}
        ${info?.ok && info?.is_video ? `<button class="btn btn-primary" id="mi-compress-btn">拿去压缩</button>` : ""}
      </div>
    </div>

    ${!info ? `
      <div class="card">
        <div class="muted" style="padding:36px;text-align:center;">
          点击右上角「从 NAS 选择文件」探测媒体流详细参数
        </div>
      </div>
    ` : !info.ok ? `
      <div class="hint-box danger">探测失败：${esc(info.error || "未知错误")}</div>
    ` : `
      <div class="card">
        <div class="card-title">
          <span>${esc(info.name)}</span>
          <span class="muted mono">${esc(info.path)}</span>
        </div>
      </div>

      <div class="grid-2">
        ${info.video ? `
          <div class="card">
            <div class="card-title">视频轨 · ${esc(info.video.resolution)}${info.video.fps ? ` · ${info.video.fps}fps` : ""}</div>
            <div class="info-kv-grid">
              ${kv("编码", info.video.codec_display)}
              ${kv("分辨率", info.video.resolution)}
              ${kv("画面比例", info.video.aspect_ratio)}
              ${kv("像素宽高比", info.video.sample_aspect_ratio)}
              ${kv("帧率", info.video.fps_text)}
              ${kv("色彩空间", info.video.color_space)}
              ${kv("位深度", info.video.bit_depth)}
              ${kv("扫描方式", info.video.field_order)}
              ${kv("视频码率", info.video.bit_rate_text)}
              ${kv("流大小", info.video.stream_size_text)}
              ${kv("总帧数", info.video.nb_frames_text)}
              ${kv("编码时间", info.video.creation_text, true)}
            </div>
          </div>
        ` : ""}

        <div class="card">
          <div class="card-title">容器总览 · ${esc((info.format_name || "").toUpperCase())}</div>
          <div class="info-kv-grid">
            ${kv("容器格式", info.format_long_name ? `${info.format_name.toUpperCase()} (${info.format_long_name})` : info.format_name.toUpperCase())}
            ${kv("总码率", info.bit_rate_text)}
            ${kv("总时长", info.duration_text)}
            ${kv("文件大小", info.size_text)}
            ${kv("流数量", `${info.video ? 1 : 0} 视频 · ${info.audios.length} 音频 · ${info.subtitles.length} 字幕`)}
            ${kv("写入程序", info.encoder, true)}
          </div>
        </div>
      </div>

      ${info.audios.length ? `
        <div class="card">
          <div class="card-title">音频轨（${info.audios.length}）</div>
          ${info.audios.map((a) => `
            <div style="border-top:1px solid var(--border);padding-top:10px;">
              <div style="font-weight:600;margin-bottom:6px;">音轨 #${a.index} · ${esc(a.codec_display)}</div>
              <div class="info-kv-grid">
                ${kv("声道", a.channel_text)}
                ${kv("采样率", a.sample_rate_text)}
                ${kv("位深度", a.bit_depth)}
                ${kv("音频码率", a.bit_rate_text)}
                ${kv("流大小", a.stream_size_text)}
                ${kv("语言", a.language)}
              </div>
            </div>
          `).join("")}
        </div>
      ` : ""}

      ${info.subtitles.length ? `
        <div class="card">
          <div class="card-title">内嵌字幕轨（${info.subtitles.length}）</div>
          <div class="info-kv-grid">
            ${info.subtitles.map((s) => kv(`字幕 #${s.index}`, `${s.codec_display} · ${s.language}${s.is_default ? " · 默认" : ""}`)).join("")}
          </div>
        </div>
      ` : ""}

      ${info.color.length ? `
        <div class="card">
          <div class="card-title">色彩元数据</div>
          <div class="info-kv-grid">
            ${info.color.map((r) => kv(r.label, r.value)).join("")}
          </div>
        </div>
      ` : ""}
    `}
  `;

  document.getElementById("mi-pick-btn").onclick = async () => {
    const picked = await openFilePicker({ title: "选择要探测的媒体文件", kind: "media", multiple: false });
    if (picked?.length) {
      local.path = picked[0];
      await probePaths([local.path]);
      renderMediaInfo(root, { goCompress });
    }
  };

  document.getElementById("mi-copy-btn")?.addEventListener("click", async () => {
    try {
      await navigator.clipboard.writeText(info.text_export);
      toast("已复制纯文本媒体信息到剪贴板", "ok");
    } catch {
      toast("浏览器剪贴板写入失败，请手动复制", "warn");
    }
  });

  document.getElementById("mi-compress-btn")?.addEventListener("click", () => {
    state.pendingCompressPaths = [local.path];
    goCompress?.();
  });
}
