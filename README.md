# 小丸工具箱 Web

部署在 NAS 或 Linux 服务器上的媒体处理工作台。通过浏览器选择挂载目录中的文件，由容器内的 FFmpeg 处理，完成后可在 NAS 目录中直接使用产物，也可从网页下载。

本项目 fork 自 [52ting/xiaowan-toolbox](https://github.com/52ting/xiaowan-toolbox)，沿用其媒体处理内核，并提供 FastAPI、WebSocket 和原生 Web 界面。感谢原作者的工作。

## 功能

- 视频压缩、自定义预设、按目标体积压缩和选段试压
- 音频、视频及字幕抽取，5.1 / 7.1 声道下混与多轨合并
- 封装混流、音轨与字幕选择、外部音轨及封面
- 媒体信息探测与文本导出，任务队列实时进度和成品下载

抽取拆分会将 ASS / SSA 字幕保存为 `.ass` 并保留样式和特效。PGS 保存为 `.sup`，其它文本字幕导出为 `.srt`。MKV 中的字体附件独立于字幕轨，抽取字幕时不会附带字体文件。

封装混流勾选「自动嵌入同目录外挂字幕」后，优先使用与源视频完全同名的字幕。如果没有匹配，再用去掉发布组和站点标签的文件名查找。例如，`series.s02e01.1080p.web.h264-poke[EZTVx.to].mkv` 可以匹配同目录的 `series.s02e01.1080p.web.h264.ass`。

以上两种方式都未匹配时，会按季集号查找。批量处理时，按剧把视频和字幕放在同一目录，工具箱逐个视频识别 `S02E01`、`S02.E01`、`S02 E01` 或 `S02-E01`。同一季集号在该目录只有一个视频和一份字幕时才会按季集号嵌入。遇到多个版本、多个字幕或多集合并文件，可将需要嵌入的字幕改成和对应视频完全同名。

同时勾选「优先将第一条外挂字幕设为默认」，即可在同一次封装中嵌入字幕并设为默认。每个视频单独判断，匹配到多份时将第一条外挂字幕设为默认，未匹配到外挂时沿用内嵌字幕的默认设置。只调整已有 AAC 音轨的影片字幕时，可将音轨编码设为「直接复制」。

如果外挂字幕的文件名没有可识别的语言后缀，可在「未标记的外挂字幕语言」选择中文或英语。封装时写入字幕轨的语言标签，已识别的外挂语言和原有内嵌字幕语言会保留。

## Docker / Web 版（NAS 挂载目录工作台）

### 1. 镜像版本说明（`intel` 精简版 vs `total` 全量版）

| 镜像版本 | Dockerfile | 基础系统 | 适用架构 | 硬件加速 |
| --- | --- | --- | --- | --- |
| **Intel 核显精简版**（需自行构建） | `Dockerfile.intel` | Alpine (`python:3.12-alpine`) | `linux/amd64` | **Intel QSV / VAAPI**（内置 `intel-media-driver` + `libvpl`） |
| **Total 全量通用版** | `Dockerfile` | Debian (`python:3.12-slim-bookworm`) | `linux/amd64`, `linux/arm64` | **NVIDIA NVENC** / VAAPI / 软编 |

两种镜像提供同一套 Web 功能。可用编码器依安装的 FFmpeg、设备及驱动而定，以「功能设置」中的检测结果为准。

### 2. 快速部署（Docker Compose / Docker CLI）

#### 方式一：Docker Compose（推荐）

参考仓库内置的 [`docker-compose.yml`](docker-compose.yml)：

```yaml
services:
  xiaowan-toolbox:
    image: mnday/xiaowan-toolbox:latest   # Intel 核显 QSV 请改为自建的 mnday/xiaowan-toolbox:intel
    container_name: xiaowan-toolbox
    restart: unless-stopped
    ports:
      - "8765:8765"
    environment:
      - TZ=Asia/Shanghai
      - XIAOWAN_MEDIA_DIR=/media
      - XIAOWAN_CONFIG_DIR=/config
      - LIBVA_DRIVER_NAME=iHD
    volumes:
      - ./data/config:/config
      - /你的NAS媒体目录:/media
    devices:
      - /dev/dri:/dev/dri   # 透传 Intel 核显，纯软编或 ARM 机器可删掉这一段
```

启动后浏览器访问 `http://<你的NAS_IP>:8765`。

#### 方式二：Docker CLI

```bash
# Intel 核显 NAS（x86_64，需先按第 3 节自行构建 intel 镜像）
docker run -d \
  --name xiaowan-toolbox \
  --restart unless-stopped \
  -p 8765:8765 \
  -e TZ=Asia/Shanghai \
  -e LIBVA_DRIVER_NAME=iHD \
  -v /你的配置目录:/config \
  -v /你的媒体目录:/media \
  --device /dev/dri:/dev/dri \
  mnday/xiaowan-toolbox:intel

# 通用 / ARM64 / NVIDIA GPU（total 版）
docker run -d \
  --name xiaowan-toolbox \
  --restart unless-stopped \
  -p 8765:8765 \
  -e TZ=Asia/Shanghai \
  -v /你的配置目录:/config \
  -v /你的媒体目录:/media \
  mnday/xiaowan-toolbox:latest
```

### 3. 自行构建镜像（Buildx）

**Intel 核显精简版（仅 `linux/amd64`，使用 `Dockerfile.intel`）：**

```bash
docker buildx build \
  --builder multiarch \
  --platform linux/amd64 \
  --file Dockerfile.intel \
  --provenance=false \
  --tag "mnday/xiaowan-toolbox:intel-$(date +%Y%m%d)" \
  --tag mnday/xiaowan-toolbox:intel \
  --push .
```

**Total 全量多架构版（`linux/amd64,linux/arm64`，使用默认 `Dockerfile`）：**

```bash
docker buildx build \
  --builder multiarch \
  --platform linux/amd64,linux/arm64 \
  --provenance=false \
  --tag "mnday/xiaowan-toolbox:$(date +%Y%m%d)" \
  --tag mnday/xiaowan-toolbox:latest \
  --push .
```

在项目根目录执行上述 Buildx 命令。镜像构建、推送和部署由使用者执行。

### 4. 媒体与配置目录

| 环境变量 | 容器默认值 | 用途 |
| --- | --- | --- |
| `XIAOWAN_CONFIG_DIR` | `/config` | 持久保存 `config.json` 和自定义预设 |
| `XIAOWAN_MEDIA_DIR` | `/media` | 文件浏览和处理的 NAS 挂载根目录 |
| `XIAOWAN_HOST` | `0.0.0.0` | 服务监听地址 |
| `XIAOWAN_PORT` | `8765` | 服务监听端口 |

默认将产物写到源文件所在目录，重名时追加序号。自定义输出目录要位于允许访问的挂载目录内，并具备写权限。Compose 和健康检查示例按容器端口 8765 配置。

Web 服务默认没有内置登录，适合部署在受信任的 NAS 网络内。

界面主题默认跟随系统配色。在「功能设置」选择浅色或深色后立即生效，并由当前浏览器记住，无痕窗口结束后会清除本次选择。通过「跟随系统设置」可恢复系统配色。

## 开发与测试

服务入口为 `web_run.py`，运行依赖在 `requirements-web.txt`。`app/core/` 负责媒体业务，`app/web/server.py` 提供 HTTP API 和 `/ws`，`app/web/static/` 提供原生页面。开发流程、OrbStack Debian 入口及临时目录约定见 [AGENTS.md](AGENTS.md)。

在 Debian 中准备项目虚拟环境。开发机需要可用的 `ffmpeg` 和 `ffprobe`，容器镜像由 Dockerfile 安装这两个程序。

```sh
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements-web.txt

verify_dir="$PWD/tmp/$(TZ=Asia/Shanghai date +%Y%m%d)"
mkdir -p "$verify_dir/config" "$verify_dir/media" "$verify_dir/test" "$verify_dir/pycache"
export TMPDIR="$verify_dir/test" PYTHONPYCACHEPREFIX="$verify_dir/pycache"

XIAOWAN_CONFIG_DIR="$verify_dir/config" XIAOWAN_MEDIA_DIR="$verify_dir/media" \
  XIAOWAN_HOST=127.0.0.1 .venv/bin/python web_run.py
```

在已配置上述临时目录的 Debian shell 中运行语法检查。本地已有 `tests/` 时可继续运行回归。GitHub 检出和镜像构建均排除此目录。

```sh
python3 -m py_compile web_run.py app/context.py app/core/*.py app/web/*.py
node --input-type=module --check < app/web/static/app.js

# 以下回归需要本地 tests/。
python3 tests/web_core_test.py
.venv/bin/python tests/web_api_test.py
python3 tests/smoke_test.py
```

本地 `tests/` 也保留了队列、目标体积预算、实际编码、帧率、下混、封面、音轨和字幕、自定义预设等专项脚本，可用对应 Python 文件单独运行。

## 许可说明

本程序自身代码以 MIT 发布，见 [LICENSE](LICENSE)。FFmpeg 的许可取决于具体构建，相关义务见 [FFmpeg 法律说明](https://ffmpeg.org/legal.html)。
