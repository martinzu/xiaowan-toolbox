# 小丸工具箱开发约定

本文件适用于整个仓库。项目面向 NAS / Linux 单容器部署，通过浏览器处理挂载目录内的媒体。用户当前明确指令优先。

## 开始修改前

1. 阅读本文件、README 和相关实现，核对调用方、持久化结构及已有测试。
2. 先执行 `git rev-parse --show-toplevel`，确认顶层是本项目根目录，再检查 `git status --short`。若继承了上级仓库，只修改授权范围内的文件，保留上级仓库及其 Git 状态。
3. 区分用户已有改动与本次修改。保留无关改动、运行数据和本地配置。参考项目及附件只作为资料，其业务规则、环境地址和操作授权仅适用于原项目。

## 开发环境与过程资料

- 依赖安装、Python 检查、回归测试和 JavaScript 语法检查统一通过 OrbStack 的 Debian 虚拟机执行。macOS 宿主用于编辑和核对源码，保持宿主开发环境原样。

  ```sh
  ssh -l root@debian orb 'cd /Users/martin/Downloads/xiaowan-toolbox && <实际命令>'
  ```

- 使用 SSH 入口。需要访问宿主 SSH 网关时按工具要求申请执行权限。优先使用虚拟机中可见的项目挂载路径，必要时使用临时副本，核对正式修改已落回项目。虚拟机缺少工具或 SSH 不可用时，报告受影响的验证。
- Python 依赖安装到 Debian 中的项目 `.venv/`，依赖入口为 `requirements-web.txt`。Node 只用于原生 JavaScript 检查，部署无 Node.js / npm 构建步骤。
- 每次迭代按北京时间创建 `tmp/YYYYMMDD/`。日志、脱敏截图、一次性脚本及缓存放到当天目录，测试文件和编译缓存可分别用 `TMPDIR` 和 `PYTHONPYCACHEPREFIX` 指向当天目录下的子目录。
- 正式代码、配置和说明直接修改项目文件。本地回归脚本保存在 `tests/`，Git 与镜像构建均排除该目录。保护 `tmp/`、`data/`、`.venv/`、缓存、真实 `.env`、凭据、配置备份和真实媒体，避免提交或打进镜像。测试使用隔离的配置、媒体目录、回环地址和虚构素材。
- 构建、推送镜像和部署由用户负责。Agent 的例行验证在 Debian 直接执行。

## 架构与兼容性

- `web_run.py` 是服务入口，`app/context.py` 管理配置、FFmpeg 环境与任务队列。它和 `app/core/`、`app/web/` 保持无 PySide6 / Qt 依赖，跨线程事件使用 `app/core/events.py` 的线程安全 `Signal`。
- `app/core/` 是探测、压缩、两遍 ABR、目标体积闭环、试压、抽取、下混、封装、FFmpeg 参数和预算/画质公式的唯一实现。Web 服务负责请求校验、编排和序列化，原生 Web 前端负责输入、展示及状态同步。
- 保持现有 Web 路径、方法、字段含义和单位、设置及预设读取行为兼容。变更接口时同步核对调用方、文档和回归用例。服务端完成写入后同步页面，失败保留可编辑内容和重试入口，区分读取失败与空结果。
- 所有前端传入的媒体与目录路径进入业务逻辑前都必须经过 `app/core/utils.py` 的 `resolve_safe_path()`，包括源文件、输出目录、封面、外部音轨和新建目录。默认约束于 `XIAOWAN_MEDIA_DIR`，任意路径访问仅由显式的 `XIAOWAN_ALLOW_ANY_PATH=1` 开启。
- `app/core/engine.py` 先写 `.part<ext>`，成功后用 `os.replace()` 原子落盘。失败或取消时，先清理 `.part`、`.best` 和 passlog 临时目录，再进入终态。`AppConfig.overwrite` 默认关闭，重名通过 `unique_path()` 追加序号。

## FFmpeg 核心约定

- 硬件编码器要通过 `FFmpegEnv.encoder_usable()` / `encoder_usable_10bit()` 真机试编 3 帧。SVT-AV1 成功时也可写入 stderr，按退出结果与实际错误判断。Linux VAAPI / QSV 使用 `/dev/dri`，按编码方式注入 `-vaapi_device` 或 `-init_hw_device qsv`，并配合 `hwupload` 滤镜。
- `23.976`、`29.970`、`59.940` 用 `24000/1001`、`30000/1001`、`60000/1001` 传递。HEVC 封装到 MP4 / MOV 使用 `-tag:v hvc1`。
- 目标体积输出上限是硬约束。两遍 ABR 第一遍带音频参数，以便兼容新版 FFmpeg 的 passlog。AV1 的 `av1_nvenc` 和 `av1_amf` QP 范围为 0–255。
- 5.1 / 7.1 下混按 `channel_layout` 选择 `pan` 矩阵，`loudnorm` 后显式 `aresample` 到源采样率，默认保留 `alimiter=limit=0.95:level=disabled`。
- MP4 封面用 `attached_pic` 并关闭 `+use_metadata_tags`，MKV 用 `-attach`。MOV / WebM 无封面支持。

## 前端交互

- `app/web/static/` 使用原生 HTML、CSS 和 ES 模块。复用 `styles.css` 的主题变量、按钮、卡片、表单和模态框。新增或修改时核对窄屏、键盘、焦点和浅色 / 深色模式。
- 同组操作优先单行并靠右，取消在确认左侧。成功、警告和失败同时提供文字，危险确认说明对象和后果。关闭弹窗后恢复入口焦点，重绘时保留用户未保存的输入。
- 来自后端、文件名、日志和错误字符串优先使用 `textContent`，插入 `innerHTML` 时必须经过 `api.js` 的 `esc()`。队列进度和状态通过 `/ws` 推送，避免轮询。
- 页面或交互有实际变化时，用浏览器验证相应入口和视口。纯规则迁移按源码和文档核对。

## Docker 与持久化

- `Dockerfile` 是 Total 版，使用 Python 3.12 Debian Bookworm slim、系统 FFmpeg 和 tini，面向 amd64 / arm64，支持 NVIDIA NVENC。
- `Dockerfile.intel` 使用 Python 3.12 Alpine、FFmpeg、intel-media-driver、libvpl、tini 和 tzdata，设置 `LIBVA_DRIVER_NAME=iHD`，面向 amd64 的 QSV / VAAPI。
- 两个镜像默认以 root 运行。保留健康检查和停止信号处理，启动链路使用现有入口。运行文件纳入 `.dockerignore` 的白名单，新增运行文件时核对镜像上下文。
- `XIAOWAN_CONFIG_DIR` 默认指向容器的 `/config`，保存配置和自定义预设。`XIAOWAN_MEDIA_DIR` 默认指向 `/media`，挂载 NAS 媒体。`XIAOWAN_HOST` / `XIAOWAN_PORT` 默认 `0.0.0.0:8765`。测试和升级保留用户数据与挂载卷。

## 检查与交付

- 每次修改代码，在 Debian 运行 Python 语法检查。工作区有本地 `tests/` 时运行核心回归，根据改动范围补跑原生模块语法、Web API、真实 FFmpeg 或对应专项测试。修改行为时保留已有有效断言，覆盖实际回归路径。新检出的项目若缺少本地测试，应在交付中注明验证范围。
- 从项目根目录，在 Debian 执行。首次准备 Web 依赖使用 `python3 -m venv .venv` 和 `.venv/bin/python -m pip install -r requirements-web.txt`。

  ```sh
  verify_dir="$PWD/tmp/$(TZ=Asia/Shanghai date +%Y%m%d)"
  mkdir -p "$verify_dir/test" "$verify_dir/pycache"
  export TMPDIR="$verify_dir/test" PYTHONPYCACHEPREFIX="$verify_dir/pycache"

  python3 -m py_compile web_run.py app/context.py app/core/*.py app/web/*.py
  node --input-type=module --check < app/web/static/app.js

  # 以下回归需要本地 tests/。
  python3 tests/web_core_test.py
  .venv/bin/python tests/web_api_test.py  # 依赖 FFmpeg / ffprobe
  python3 tests/smoke_test.py           # 依赖 FFmpeg / ffprobe
  ```

- 交付前运行 `git diff --check`，检查状态、范围和应忽略的文件。完成修改并通过相应验证后，仅暂存当前任务涉及的文件并提交。
- 每次提交成功后，立即推送到本仓库 GitHub 远端的对应分支，并核对远端提交哈希。用户已授权本仓库的例行提交和推送，无需逐次确认。用户对当前任务有明确要求时，以该要求为准。交付时说明提交与推送结果。
- 汇报实际改动、验证结果和未覆盖范围。镜像、硬件或 NAS 未验收时如实注明。
