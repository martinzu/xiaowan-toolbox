# 小丸工具箱 Web 版（Docker / NAS 单容器）

在原版 `app/core/` 纯逻辑层去 Qt 化的基础上，封装了 **FastAPI + WebSocket + 零构建原生 Web 界面**，打包为前后端一体单容器镜像，面向 NAS 挂载目录就地处理音视频。

## 快速启动（Docker Compose）

```bash
docker compose up -d --build
```

启动后访问：`http://<你的NAS_IP>:8765`

## 挂载与环境变量说明

查看 [docker-compose.yml](docker-compose.yml)：

| 配置项 | 默认值 | 说明 |
| --- | --- | --- |
| 端口映射 | `8765:8765` | Web 界面与 WebSocket 实时状态端口 |
| `/config` 卷 | `./data/config` | 持久化 `config.json`（设置与自定义预设） |
| `/media` 卷 | `./data/media` | 挂载宿主机 NAS 媒体目录（建议直接映射到你的影视/素材目录） |
| `PUID` / `PGID` | `0` / `0` | 宿主机用户 UID/GID（群晖 / Unraid / TrueNAS 建议设为对应账号 ID，保证输出文件权限一致） |
| `XIAOWAN_MEDIA_DIR` | `/media` | 容器内允许浏览器访问和输出的媒体根目录（防越权路径校验） |
| `XIAOWAN_CONFIG_DIR` | `/config` | 配置文件存储目录 |
| `TZ` | `Asia/Shanghai` | 容器时区 |

## 常用 NAS 挂载示例

```yaml
volumes:
  - /volume1/docker/xiaowan/config:/config
  - /volume1/video:/media
```

若宿主机配有 NVIDIA 显卡并已安装 `nvidia-container-toolkit`，取消 [docker-compose.yml](docker-compose.yml) 末尾 `deploy` 段注释即可启用 `h264_nvenc` / `hevc_nvenc` / `av1_nvenc` 硬件加速。

## 测试

在容器内验证全部核心逻辑与 Web 接口：

```bash
docker run --rm -v "$PWD/tests:/app/tests:ro" xiaowan-toolbox-web:latest \
  sh -c "python /app/tests/web_core_test.py && python /app/tests/web_api_test.py && python /app/tests/smoke_test.py"
```
