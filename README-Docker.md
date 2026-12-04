# 小丸工具箱 Web 版（Docker / NAS 单容器）

完整说明与部署指南已合并至 [README.md](README.md#docker--web-版nas-挂载目录工作台)。

* `Dockerfile`：**Total 全量多架构版**（Debian Bookworm，`linux/amd64` + `linux/arm64`，支持 NVIDIA NVENC / 软编）
* `Dockerfile.intel`：**Intel 核显精简版**（Alpine Linux，`linux/amd64`，内置 `intel-media-driver` + `libvpl`，体积更小，支持 Intel QSV / VAAPI）
