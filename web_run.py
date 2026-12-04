#!/usr/bin/env python3
"""小丸工具箱 Web 版启动入口。"""

from __future__ import annotations

import os
import uvicorn


def main() -> None:
    host = os.environ.get("XIAOWAN_HOST", "0.0.0.0")
    port = int(os.environ.get("XIAOWAN_PORT", "8765"))
    uvicorn.run(
        "app.web.server:app",
        host=host,
        port=port,
        log_level=os.environ.get("XIAOWAN_LOG_LEVEL", "info"),
    )


if __name__ == "__main__":
    main()
