# AGENTS.md — 开发约定与项目约束

本文档用于约束后续在本仓库中开发、修改与测试时的架构边界和关键实现约定。

---

## 1. 架构分层与依赖隔离

* **`app/core/` 与 `app/context.py` 严禁引入 `PySide6` / Qt**：
  * 事件机制统一使用 `app/core/events.py` 中的纯 Python `Signal`（线程安全 `.connect` / `.disconnect` / `.emit`）。
  * Web 服务与 Docker 容器仅安装 `requirements-web.txt`，绝不可让 `app/core/`、`app/context.py` 或 `app/web/` 依赖桌面 GUI 库。
* **`app/core/` 是唯一的压制/探测/预算真值来源**：
  * 业务与 FFmpeg 命令构造（压缩、两遍 ABR、目标体积闭环修正、试压、抽取、声道下混、封装混流、媒体探测）全部留在 `app/core/`。
  * Web 层（`app/web/server.py`）与前端（`app/web/static/`）只做参数传递、能力查询和结果展示，不要在接口层或前端 JS 里重新拼装 FFmpeg 命令或重复实现预算/画质公式。

## 2. Docker 与运行环境约定

* **单容器前后端一体（双 Dockerfile 体系）**：
  * `Dockerfile`（**Total 全量多架构版**）：基于 `python:3.12-slim-bookworm`，安装系统 `ffmpeg` 与 `tini`，支持 `linux/amd64` + `linux/arm64` 以及 NVIDIA NVENC 硬件加速。
  * `Dockerfile.intel`（**Intel 核显精简版**）：基于 `python:3.12-alpine`，安装 `ffmpeg`、`intel-media-driver`、`libvpl`、`tini`、`tzdata`，设置 `LIBVA_DRIVER_NAME=iHD`，专注 `linux/amd64` 体积优化与 Intel QSV/VAAPI 硬件加速。
  * **默认以 `root` 启动镜像**：不要引入 `PUID`/`PGID` 或 `gosu` 降权切换逻辑，保持启动链路简单可靠。
  * 前端为**零构建原生 ES 模块**（`app/web/static/`），不引入 Node.js / npm 构建步骤，保证多架构镜像构建轻量且无需额外编译工具链。
* **持久化与环境变量**：
  * `XIAOWAN_CONFIG_DIR`（容器默认 `/config`）：存放 `config.json` 与自定义预设。
  * `XIAOWAN_MEDIA_DIR`（容器默认 `/media`）：NAS 挂载根目录。
  * `XIAOWAN_HOST` / `XIAOWAN_PORT`：默认 `0.0.0.0:8765`。

## 3. NAS 路径安全与文件处理约束

* **路径白名单校验**：
  * 所有前端传入的文件或目录路径（源文件、输出目录、封面图、外部音轨、新建目录）在进入业务逻辑前，必须经过 `app/core/utils.py` 的 `resolve_safe_path()` 校验，禁止目录穿越（`../`）访问 `XIAOWAN_MEDIA_DIR` 之外的宿主/容器系统路径（除非显式设置 `XIAOWAN_ALLOW_ANY_PATH=1`）。
* **原子写入与半成品清理**：
  * `app/core/engine.py` 使用 `.part<ext>` 临时文件进行编码，成功后再 `os.replace()` 到目标文件；取消或失败时必须在设置终态之前清理 `.part`、`.best` 和 `passlog` 临时目录。
* **默认不覆盖已有文件**：
  * `AppConfig.overwrite` 默认为 `False`，目标重名时通过 `unique_path()` 追加 `_1`、`_2`。

## 4. FFmpeg 核心规则（修改前务必守住）

* **硬件编码器必须真机试编**：不能只看 `ffmpeg -encoders` 列表，需走 `FFmpegEnv.encoder_usable()` / `encoder_usable_10bit()` 试编 3 帧验证；SVT-AV1 成功时也会输出 `Svt[info]` 到 stderr，不可把非空 stderr 直接判为失败；Linux 下 VAAPI / QSV 探测与编码需挂载 `/dev/dri` 并注入 `-vaapi_device` / `-init_hw_device qsv` 与 `hwupload` 滤镜。
* **精确帧率与标签**：
  * `23.976` / `29.970` / `59.940` 必须传分数字符串（如 `24000/1001`），不要写小数。
  * HEVC 封装进 MP4 / MOV 必须加 `-tag:v hvc1`（确保 Safari / 浏览器 MSE / QuickTime 兼容）。
* **按文件大小（目标体积）铁律**：
  * 严格遵守「最终输出不超过目标体积」，两遍 ABR 第一遍必须带音频参数（避免新版 ffmpeg passlog 缺音频日志报错）；`av1_nvenc` / `av1_amf` QP 量程为 `0~255`，不可硬钳到 `51`。
* **声道下混与封面支持**：
  * 5.1 / 7.1 下混必须按 `channel_layout` 映射 `pan` 滤镜矩阵；开启 `loudnorm` 后必须显式 `aresample` 拉回源采样率；默认保留 `alimiter=limit=0.95:level=disabled`。
  * 封装封面：`MP4` 走 `attached_pic`（且不能与 `+use_metadata_tags` 同时开启）、`MKV` 走 `-attach`、`MOV`/`WebM` 不支持封面。

## 5. 前端开发约束

* 前端文件位于 `app/web/static/`，采用原生 HTML + CSS + ES Modules。
* 所有插入到 `innerHTML` 的后端/文件名/日志/错误字符串必须经过 `api.js` 的 `esc()` 转义，防止 XSS。
* 队列进度与状态刷新通过 `/ws` WebSocket 实时推送更新，避免轮询。

## 6. 测试与提交检查

* Agent 侧每次修改代码后，应运行 Python 语法检查与核心测试：

```bash
python3 -m py_compile web_run.py app/context.py app/core/*.py app/web/*.py
python3 tests/web_core_test.py
```

* 发布 / 构建镜像前可在容器内跑全链路回归测试：

```bash
docker build -t xiaowan-toolbox-web:latest .
docker run --rm -v "$PWD/tests:/app/tests:ro" xiaowan-toolbox-web:latest \
  sh -c "python /app/tests/web_core_test.py && python /app/tests/web_api_test.py && python /app/tests/smoke_test.py"
```

提交到 Git 前请确认 `data/`、`__pycache__/`、`.venv/` 等运行时或缓存目录未被纳入版本控制。
