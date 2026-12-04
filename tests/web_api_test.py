#!/usr/bin/env python3
"""Web 容器端到端测试：真实启动 FastAPI + Uvicorn + FFmpeg + WebSocket 验证。"""

from __future__ import annotations

import asyncio
import json
import os
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
from pathlib import Path

import websockets

ROOT = Path(__file__).resolve().parents[1]
TMP = Path(tempfile.mkdtemp(prefix="xiaowan_web_e2e_"))
CFG_DIR = TMP / "config"
MEDIA_DIR = TMP / "media"
CFG_DIR.mkdir()
MEDIA_DIR.mkdir()

PORT = 18765
BASE = f"http://127.0.0.1:{PORT}"
PASS, FAIL = [], []


def check(name: str, ok: bool, detail: str = "") -> None:
    (PASS if ok else FAIL).append(name)
    print(f"  {'✔' if ok else '✘'} {name}" + (f" —— {detail}" if detail else ""))


def req(method: str, path: str, body: dict | None = None) -> tuple[int, dict | bytes]:
    data = json.dumps(body).encode("utf-8") if body is not None else None
    headers = {"Content-Type": "application/json"} if body is not None else {}
    r = urllib.request.Request(f"{BASE}{path}", data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(r, timeout=20) as resp:
            raw = resp.read()
            ctype = resp.headers.get("Content-Type", "")
            if "application/json" in ctype:
                return resp.status, json.loads(raw.decode("utf-8"))
            return resp.status, raw
    except urllib.error.HTTPError as e:
        raw = e.read()
        try:
            return e.code, json.loads(raw.decode("utf-8"))
        except Exception:
            return e.code, {"raw_error": raw.decode("utf-8", "replace")}


async def check_ws_snapshot() -> dict:
    async with websockets.connect(f"ws://127.0.0.1:{PORT}/ws") as ws:
        msg = await asyncio.wait_for(ws.recv(), timeout=5)
        return json.loads(msg)


def wait_task_done(tid: str, timeout_s: float = 45.0) -> dict | None:
    deadline = time.time() + timeout_s
    while time.time() < deadline:
        _, q = req("GET", "/api/tasks")
        t = next((x for x in q["tasks"] if x["id"] == tid), None)
        if t and t["is_finished"]:
            return t
        time.sleep(0.25)
    return None


def main() -> int:
    env = dict(os.environ)
    env["XIAOWAN_CONFIG_DIR"] = str(CFG_DIR)
    env["XIAOWAN_MEDIA_DIR"] = str(MEDIA_DIR)
    env["XIAOWAN_HOST"] = "127.0.0.1"
    env["XIAOWAN_PORT"] = str(PORT)
    env["XIAOWAN_LOG_LEVEL"] = "warning"

    srv = subprocess.Popen(
        [sys.executable, str(ROOT / "web_run.py")],
        cwd=str(ROOT),
        env=env,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
    )
    try:
        ready = False
        for _ in range(40):
            try:
                code, data = req("GET", "/api/health")
                if code == 200 and data.get("ok"):
                    ready = True
                    break
            except Exception:
                time.sleep(0.25)

        check("Web 服务启动并响应 /api/health", ready)
        if not ready:
            return 1

        print("[1] 能力矩阵与静态页面")
        code, caps = req("GET", "/api/capabilities")
        check("GET /api/capabilities 返回预设与编码器", code == 200 and len(caps["presets"]) >= 5)
        h_code, h_body = req("GET", "/")
        check("GET / 返回前端首页", h_code == 200 and b"xiaowan" in h_body.lower() or b"\xe5\xb0\x8f\xe4\xb8\xb8" in h_body)

        print("\n[2] NAS 目录管理与路径安全")
        mk_c, _ = req("POST", "/api/fs/mkdir", {"parent": "", "name": "nas_movies"})
        check("POST /api/fs/mkdir 创建目录", mk_c == 200)
        ls_c, ls_d = req("GET", "/api/fs/list")
        check("GET /api/fs/list 列出目录", ls_c == 200 and any(d["name"] == "nas_movies" for d in ls_d["dirs"]))
        sec_c, _ = req("GET", "/api/fs/list?path=/etc")
        check("路径越权 /etc 返回 403", sec_c == 403)

        print("\n[3] WebSocket 快照与设置 / 自定义预设")
        snap = asyncio.run(check_ws_snapshot())
        check("WS /ws 收到初始 snapshot", snap.get("type") == "snapshot")

        sc, sd = req("PUT", "/api/settings", {"concurrency": 2, "theme": "dark"})
        check("PUT /api/settings 保存主题与并发", sc == 200 and sd["config"]["theme"] == "dark")

        ac, ad = req("POST", "/api/presets/custom", {
            "name": "NAS归档",
            "video": {"codec": "libx264", "crf": 24, "container": "mp4"},
        })
        check("POST /api/presets/custom 新增预设", ac == 200)
        pid = ad["preset"]["id"]
        dc, _ = req("DELETE", f"/api/presets/custom/{pid}")
        check("DELETE /api/presets/custom 删除预设", dc == 200)

        print("\n[4] 真实 FFmpeg 全链路（探测 / 压制 / 抽取 / 封装 / 下载）")
        sample = MEDIA_DIR / "nas_movies" / "demo.mp4"
        subprocess.run([
            "ffmpeg", "-hide_banner", "-y",
            "-f", "lavfi", "-i", "testsrc2=size=320x240:rate=25",
            "-f", "lavfi", "-i", "sine=frequency=440:sample_rate=44100",
            "-t", "2", "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p",
            "-c:a", "aac", "-b:a", "96k", str(sample),
        ], check=True, capture_output=True)

        pc, pd = req("POST", "/api/probe", {"paths": [str(sample)]})
        check("POST /api/probe 探测真实视频", pc == 200 and pd["items"][0]["ok"])

        ec, ed = req("POST", "/api/compress/estimate", {
            "path": str(sample),
            "mode": "size",
            "settings": {"codec": "libx264", "container": "mp4", "audio_codec": "aac"},
            "target_size_mb": 0.4,
            "audio_mode": "aac",
        })
        check("POST /api/compress/estimate 目标体积可行性评估", ec == 200 and ed.get("ok"), str(ed))

        cc, cd = req("POST", "/api/compress/submit", {
            "paths": [str(sample)],
            "mode": "preset",
            "settings": {"codec": "libx264", "crf": 28, "preset": "ultrafast", "container": "mp4", "audio_codec": "aac"},
        })
        check("POST /api/compress/submit 入队", cc == 200 and len(cd["created"]) == 1)
        t1 = wait_task_done(cd["created"][0]["id"])
        check("压缩任务真实跑完", bool(t1 and t1["status"] == "done"), t1.get("error", "") if t1 else "timeout")
        if t1 and t1["status"] == "done":
            dlc, dlb = req("GET", f"/api/tasks/{t1['id']}/download")
            check("成品文件可通过 HTTP 下载", dlc == 200 and len(dlb) > 1000)

        xc, xd = req("POST", "/api/extract/submit", {
            "mode": "audio",
            "paths": [str(sample)],
            "format_key": "mp3",
            "bitrate_kbps": 128,
        })
        check("POST /api/extract/submit 提取音频入队", xc == 200)
        t2 = wait_task_done(xd["created"][0]["id"])
        check("音频提取任务真实跑完", bool(t2 and t2["status"] == "done"))

        rc, rd = req("POST", "/api/remux/submit", {
            "paths": [str(sample)],
            "container": "mkv",
            "audio_codec": "copy",
        })
        check("POST /api/remux/submit 换壳 MKV 入队", rc == 200)
        t3 = wait_task_done(rd["created"][0]["id"])
        check("封装混流任务真实跑完", bool(t3 and t3["status"] == "done"))

        szc, szd = req("POST", "/api/compress/submit", {
            "paths": [str(sample)],
            "mode": "size",
            "settings": {"codec": "libx264", "preset": "ultrafast", "container": "mp4", "audio_codec": "aac"},
            "target_size_mb": 0.4,
            "audio_mode": "aac",
            "policy": "strict",
        })
        check("POST /api/compress/submit 目标体积模式入队", szc == 200 and len(szd["created"]) == 1)
        t4 = wait_task_done(szd["created"][0]["id"])
        check("目标体积严格模式真实跑完且不超标", bool(t4 and t4["status"] == "done" and t4["out_size"] <= int(0.4 * 1024 * 1024)))

        dc, dd = req("POST", "/api/downmix/submit", {
            "paths": [str(sample)],
            "merge": False,
            "settings": {"target_channels": 1, "container": "mp4", "audio_bitrate_kbps": 128},
        })
        check("POST /api/downmix/submit 下混入队", dc == 200 and len(dd["created"]) == 1)
        t5 = wait_task_done(dd["created"][0]["id"])
        check("声道下混任务真实跑完", bool(t5 and t5["status"] == "done"))

        print(f"\n通过 {len(PASS)} 项，失败 {len(FAIL)} 项")
        return 0 if not FAIL else 1
    finally:
        srv.terminate()
        try:
            _, err_out = srv.communicate(timeout=5)
            if FAIL and err_out:
                print("\n[Server stderr]\n" + err_out.decode("utf-8", "replace"))
        except subprocess.TimeoutExpired:
            srv.kill()


if __name__ == "__main__":
    raise SystemExit(main())
