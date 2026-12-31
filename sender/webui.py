#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
webui.py — AirBridge 发送端本地 Web 界面（Python 3.8 标准库，仅监听 127.0.0.1）

作用：
  在浏览器里上传文件（.docx / .md / .txt / …）或直接录入文本 → 后台生成二维码帧与 player.html
  → 页面浮窗显示进度 → 完成后点击“打开播放页”在新标签页打开 player.html。

路由：
  GET  /                     本地界面 webui.html
  POST /api/generate         提交任务（JSON），立即返回 job id
  GET  /api/job?id=<job>     查询任务进度/结果
  GET  /api/jobs             最近生成记录
  GET  /out/<job>/player.html 等产物（仅白名单文件）

启动：python webui.py            （默认 http://127.0.0.1:8765/）
      python webui.py --port 9000 --no-open
"""
import argparse
import base64
import errno
import json
import os
import re
import secrets
import shutil
import sys
import threading
import time
import traceback
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlparse, parse_qs

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)
import airbridge as ab  # noqa: E402

ID_RE = re.compile(r"^[0-9a-f]{8}$")
OUT_RE = re.compile(r"^(player\.html|single\.png|single\.txt|source\.txt|meta\.json|frames/\d{4}\.png)$")

JOBS = {}
JOBS_LOCK = threading.RLock()

CFG = {
    "root": "",
    "jobs_dir": "",
    "receiver": ab.DEFAULT_RECEIVER_URL,
    "keep": 30,
    "html_path": os.path.join(HERE, "webui.html"),
    "max_text_bytes": 600 * 1024,
    "max_upload": 6 * 1024 * 1024,
    "max_body": 12 * 1024 * 1024,
    "host_local": True,
}


class ApiError(Exception):
    """可直接回给前端显示的错误。"""


def _ts():
    return time.time()


def _now():
    return time.strftime("%Y-%m-%d %H:%M:%S")


def _human(n):
    if n < 1024:
        return "%d B" % n
    if n < 1024 * 1024:
        return "%.1f KB" % (n / 1024.0)
    return "%.2f MB" % (n / 1024.0 / 1024.0)


# ============================================================================
# 任务管理
# ============================================================================

def _snapshot(job):
    """给前端的最小任务视图。"""
    with JOBS_LOCK:
        out = {
            "id": job["id"], "state": job["state"], "stage": job.get("stage", ""),
            "percent": job.get("percent", 0), "message": job.get("message", ""),
            "created": job.get("created", ""), "input": job.get("input", {}),
            "elapsed": round(_ts() - job.get("ts", _ts()), 1) if job["state"] == "running" else job.get("elapsed", 0),
        }
        if job.get("result") is not None:
            out["result"] = job["result"]
        if job.get("error"):
            out["error"] = job["error"]
        return out


def _set_progress(job, stage, pct, msg):
    with JOBS_LOCK:
        job["stage"] = stage
        job["percent"] = max(0, min(100, int(pct)))
        job["message"] = msg


def _fail(job, outdir, message):
    with JOBS_LOCK:
        job["state"] = "error"
        job["error"] = message
        job["elapsed"] = round(_ts() - job.get("ts", _ts()), 1)
        job["message"] = "生成失败"
    try:
        with open(os.path.join(outdir, "error.txt"), "w", encoding="utf-8", newline="\n") as f:
            f.write(message + "\n")
    except Exception:
        pass


def _prune():
    keep = CFG["keep"]
    if keep is None or keep <= 0:
        return
    with JOBS_LOCK:
        done = sorted(
            [(j.get("ts", 0), jid) for jid, j in JOBS.items() if j.get("state") in ("done", "error")],
            reverse=False,
        )
        excess = len(done) - keep
    if excess <= 0:
        return
    jobs_dir = os.path.abspath(CFG["jobs_dir"])
    for _, jid in done[:excess]:
        if not ID_RE.match(jid):
            continue
        d = os.path.abspath(os.path.join(jobs_dir, jid))
        # 双保险：只删 jobs 目录下、8 位十六进制命名的任务目录
        if os.path.dirname(d) != jobs_dir:
            continue
        shutil.rmtree(d, ignore_errors=True)
        with JOBS_LOCK:
            JOBS.pop(jid, None)


def _run_job(job_id, p):
    job = JOBS[job_id]
    outdir = os.path.join(CFG["jobs_dir"], job_id)
    name = p.get("name") or ""
    try:
        _set_progress(job, "parse", 2, "读取输入…")
        os.makedirs(outdir, exist_ok=True)
        notes = []

        if p["mode"] == "file":
            indir = os.path.join(outdir, "input")
            os.makedirs(indir, exist_ok=True)
            src_path = os.path.join(indir, p["filename"])
            with open(src_path, "wb") as f:
                f.write(p["_raw"])
            ext = os.path.splitext(p["filename"])[1].lower()
            name = name or p["filename"]
            if ext == ".docx":
                _set_progress(job, "parse", 5, "解析 Word 文档（标题 / 列表 / 表格 → Markdown）…")
                try:
                    conv = ab.DocxConverter(src_path)
                    md, notes = conv.convert()
                except Exception as e:
                    raise ab.AirBridgeError(
                        "无法解析该 .docx（文件可能损坏、加密，或并非真正的 Word 文档）。请用 Word 打开后“另存为 .docx”重试。"
                        "（%s）" % (str(e) or e.__class__.__name__))
                text = ab.normalize_text(md)
                fmt = "markdown"
            else:
                text = ab.normalize_text(ab.read_text_file(src_path))
                fmt = "markdown" if (p["as_md"] or ext in (".md", ".markdown")) else "text"
            _set_progress(job, "parse", 9, "已解析：%d 字" % len(text))
        else:
            text = ab.normalize_text(p["text"])
            fmt = "markdown" if p["as_md"] else "text"
            name = name or "文本材料"

        with JOBS_LOCK:
            job["input"].update({"name": name, "chars": len(text), "fmt": fmt})

        if not text.strip():
            raise ab.AirBridgeError("输入内容为空。")
        raw_len = len(text.encode("utf-8"))
        if raw_len > CFG["max_text_bytes"]:
            raise ab.AirBridgeError(
                "解析后的文本约 %s，超过单次上限 %s；请按章节拆分后分多次传输。"
                % (_human(raw_len), _human(CFG["max_text_bytes"])))

        def progress(stage, pct, msg):
            _set_progress(job, stage, pct, msg)

        if p["single"]:
            res = ab.generate_single(text, outdir, name, ecc=p["ecc"], progress=progress)
            result = {
                "mode": "single", "name": name, "fmt": fmt,
                "chars": res["chars"], "raw_len": res["raw_len"],
                "qr_version": res["qr_version"], "qr_size": res["qr_size"],
                "ecc": res["ecc"], "scale": res["scale"],
                "single_bytes": res["single_bytes"], "near_limit": res["near_limit"],
                "single_url": "/out/%s/single.png" % job_id,
                "source_url": "/out/%s/single.txt" % job_id,
            }
        else:
            res = ab.generate_multi(text, fmt, name, notes, outdir, ecc=p["ecc"], chunk=p["chunk"],
                                    scale=0, interval=p["interval"], receiver=CFG["receiver"],
                                    write_png=True, progress=progress)
            meta = res["meta"]
            result = {
                "mode": "multi", "name": name, "fmt": fmt,
                "sid": res["sid"], "frames": res["frames"], "chunk": res["chunk"],
                "max_len": res["max_len"], "chars": meta["chars"], "raw_len": meta["raw_len"],
                "clen": meta["clen"], "sha": res["sha"], "sha_short": res["sha_short"],
                "ecc": res["ecc"], "qr_version": res["qr_version"], "qr_size": res["qr_size"],
                "scale": res["scale"], "interval": res["interval"], "est": res["est"],
                "player_bytes": res["player_bytes"], "png_count": res["png_count"],
                "notes": notes,
                "player_url": "/out/%s/player.html" % job_id,
                "source_url": "/out/%s/source.txt" % job_id,
            }

        result["created"] = job.get("created") or _now()
        result["job"] = job_id
        result["receiver"] = CFG["receiver"]
        result["artifacts_dir"] = outdir

        with open(os.path.join(outdir, "result.json"), "w", encoding="utf-8", newline="\n") as f:
            json.dump(result, f, ensure_ascii=False, indent=2)
        with open(os.path.join(outdir, "job.json"), "w", encoding="utf-8", newline="\n") as f:
            json.dump({"created": job["created"], "input": job["input"]}, f, ensure_ascii=False, indent=2)

        with JOBS_LOCK:
            job["result"] = result
            job["elapsed"] = round(_ts() - job["ts"], 1)
            job["state"] = "done"
            job["stage"] = "done"
            job["percent"] = 100
            job["message"] = "完成"
    except ab.AirBridgeError as e:
        _fail(job, outdir, str(e))
    except Exception as e:  # noqa: BLE001
        traceback.print_exc()
        _fail(job, outdir, "内部错误：%s" % (str(e) or e.__class__.__name__))
    finally:
        try:
            _prune()
        except Exception:
            pass


def _clean_filename(fn):
    fn = os.path.basename(str(fn or "").replace("\\", "/"))
    fn = re.sub(r'[\\/:*?"<>|\x00-\x1f]', "_", fn).strip(" .")
    return (fn or "upload.bin")[:120]


def _parse_payload(payload):
    if not isinstance(payload, dict):
        raise ApiError("请求格式无效。")
    mode = payload.get("mode")
    if mode not in ("text", "file"):
        raise ApiError("参数 mode 无效。")

    try:
        interval = float(payload.get("interval", 1.2))
    except (TypeError, ValueError):
        interval = 1.2
    interval = max(0.5, min(5.0, interval))

    try:
        chunk = int(payload.get("chunk", 1000))
    except (TypeError, ValueError):
        chunk = 1000
    chunk = max(200, min(2100, chunk))

    ecc = str(payload.get("ecc", "L")).upper()
    if ecc not in ("L", "M", "Q", "H"):
        ecc = "L"

    p = {
        "mode": mode,
        "name": str(payload.get("name") or "").strip()[:120],
        "as_md": bool(payload.get("as_md")),
        "single": bool(payload.get("single")),
        "interval": interval,
        "chunk": chunk,
        "ecc": ecc,
    }

    if mode == "text":
        txt = payload.get("text")
        if not isinstance(txt, str) or not txt.strip():
            raise ApiError("请输入要传输的文本内容。")
        if len(txt.encode("utf-8", "ignore")) > CFG["max_text_bytes"]:
            raise ApiError("文本过大（超过 %s），请按章节拆分后分多次传输。" % _human(CFG["max_text_bytes"]))
        p["text"] = txt
    else:
        fn = _clean_filename(payload.get("filename"))
        ext = os.path.splitext(fn)[1].lower()
        if ext == ".doc":
            raise ApiError("老版 .doc 二进制格式无法用标准库解析：请在 Word 中“另存为 .docx”或 .txt 后再上传。")
        if ext == ".pdf":
            raise ApiError("PDF 无法用标准库抽取文本：请先转成 .docx 或 .txt 后再上传。")
        b64 = payload.get("content_b64")
        if not isinstance(b64, str) or not b64:
            raise ApiError("没有收到文件内容。")
        try:
            raw = base64.b64decode(b64, validate=False)
        except Exception:
            raise ApiError("文件内容解码失败，请重新选择文件。")
        if not raw:
            raise ApiError("文件为空。")
        if len(raw) > CFG["max_upload"]:
            raise ApiError("文件过大（%s），单次上限 %s；请拆分后再传。" % (_human(len(raw)), _human(CFG["max_upload"])))
        p["filename"] = fn
        p["_raw"] = raw
    return p


def _start_job(payload):
    p = _parse_payload(payload)
    with JOBS_LOCK:
        job_id = secrets.token_hex(4)
        while job_id in JOBS or os.path.exists(os.path.join(CFG["jobs_dir"], job_id)):
            job_id = secrets.token_hex(4)
        created = _now()
        inp = {"source": p["mode"], "single": bool(p["single"]),
               "name": p["name"] or (p.get("filename") or "文本材料")}
        if p["mode"] == "file":
            inp["filename"] = p["filename"]
            inp["size"] = len(p["_raw"])
        else:
            inp["chars"] = len(p["text"])
        job = {
            "id": job_id, "ts": _ts(), "created": created, "state": "running",
            "stage": "queued", "percent": 1, "message": "已提交，准备生成…",
            "input": inp, "result": None, "error": None, "elapsed": 0,
        }
        JOBS[job_id] = job
    t = threading.Thread(target=_run_job, args=(job_id, p), name="ab-job-" + job_id, daemon=True)
    t.start()
    return job


def _load_history():
    jobs_dir = CFG["jobs_dir"]
    if not os.path.isdir(jobs_dir):
        return
    for name in os.listdir(jobs_dir):
        if not ID_RE.match(name):
            continue
        d = os.path.join(jobs_dir, name)
        rp = os.path.join(d, "result.json")
        if not os.path.isfile(rp):
            continue
        try:
            with open(rp, "r", encoding="utf-8") as f:
                res = json.load(f)
            info = {}
            jp = os.path.join(d, "job.json")
            if os.path.isfile(jp):
                with open(jp, "r", encoding="utf-8") as f:
                    info = json.load(f)
            ts = os.path.getmtime(rp)
        except Exception:
            continue
        JOBS[name] = {
            "id": name, "ts": ts, "created": res.get("created") or info.get("created") or "",
            "state": "done", "stage": "done", "percent": 100, "message": "完成",
            "input": info.get("input") or {"source": "file", "name": res.get("name", ""),
                                           "single": res.get("mode") == "single"},
            "result": res, "error": None, "elapsed": 0,
        }


# ============================================================================
# HTTP 服务
# ============================================================================

class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    server_version = "AirBridgeWeb/1.0"

    def log_message(self, fmt, *args):
        sys.stdout.write("[%s] %s\n" % (time.strftime("%H:%M:%S"), fmt % args))
        sys.stdout.flush()

    # ---------- 响应工具 ----------
    def _send(self, code, body, ctype, extra=None):
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        if extra:
            for k, v in extra.items():
                self.send_header(k, v)
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def _json(self, code, obj):
        body = json.dumps(obj, ensure_ascii=False).encode("utf-8")
        self._send(code, body, "application/json; charset=utf-8", {"Cache-Control": "no-store"})

    def _err(self, code, msg):
        self._json(code, {"ok": False, "error": msg})

    # ---------- GET ----------
    def do_HEAD(self):
        self.do_GET()

    def do_GET(self):
        try:
            u = urlparse(self.path)
            path = u.path
            qs = parse_qs(u.query)

            if path in ("/", "/index.html"):
                try:
                    with open(CFG["html_path"], "rb") as f:
                        body = f.read()
                except OSError:
                    self._err(500, "找不到界面文件 webui.html")
                    return
                self._send(200, body, "text/html; charset=utf-8", {"Cache-Control": "no-cache"})
                return

            if path == "/favicon.ico":
                self._send(204, b"", "image/x-icon")
                return

            if path == "/api/info":
                self._json(200, {"ok": True, "receiver": CFG["receiver"],
                                 "host_local": CFG["host_local"], "out_root": CFG["root"]})
                return

            if path == "/api/jobs":
                with JOBS_LOCK:
                    items = sorted(JOBS.values(), key=lambda j: j.get("ts", 0), reverse=True)[:40]
                    out = []
                    for j in items:
                        r = j.get("result") or {}
                        inp = j.get("input") or {}
                        out.append({
                            "id": j["id"], "state": j["state"], "created": j.get("created", ""),
                            "mode": r.get("mode") or ("single" if inp.get("single") else "multi"),
                            "source": inp.get("source") or "file",
                            "name": r.get("name") or inp.get("name", ""),
                            "chars": r.get("chars") or inp.get("chars"),
                            "frames": r.get("frames"), "sid": r.get("sid"),
                            "sha_short": r.get("sha_short"), "est": r.get("est"),
                            "player_url": r.get("player_url"), "single_url": r.get("single_url"),
                        })
                self._json(200, {"ok": True, "jobs": out})
                return

            if path == "/api/job":
                jid = (qs.get("id") or [""])[0]
                if not ID_RE.match(jid):
                    self._err(400, "任务编号无效。")
                    return
                with JOBS_LOCK:
                    job = JOBS.get(jid)
                    snap = _snapshot(job) if job else None
                if not snap:
                    self._err(404, "任务不存在或已清理。")
                    return
                self._json(200, {"ok": True, "job": snap})
                return

            if path.startswith("/out/"):
                parts = path[5:].split("/")
                jid = parts[0] if parts else ""
                rel = "/".join(parts[1:])
                if not ID_RE.match(jid) or not OUT_RE.match(rel):
                    self._err(404, "文件不存在。")
                    return
                fp = os.path.join(CFG["jobs_dir"], jid, rel.replace("/", os.sep))
                if not os.path.isfile(fp):
                    self._err(404, "文件不存在。")
                    return
                ext = os.path.splitext(fp)[1].lower()
                ctype = {
                    ".html": "text/html; charset=utf-8",
                    ".png": "image/png",
                    ".txt": "text/plain; charset=utf-8",
                    ".json": "application/json; charset=utf-8",
                }.get(ext, "application/octet-stream")
                with open(fp, "rb") as f:
                    body = f.read()
                self._send(200, body, ctype, {"Cache-Control": "no-store"})
                return

            self._err(404, "未找到该地址。")
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
            pass
        except Exception as e:  # noqa: BLE001
            traceback.print_exc()
            try:
                self._err(500, "服务器内部错误：%s" % e)
            except Exception:
                pass

    # ---------- POST ----------
    def do_POST(self):
        try:
            u = urlparse(self.path)
            def reject(code, msg):
                self.close_connection = True
                self._err(code, msg)

            if u.path != "/api/generate":
                reject(404, "未找到该地址。")
                return
            ln = self.headers.get("Content-Length")
            if ln is None:
                reject(411, "缺少 Content-Length。")
                return
            try:
                ln = int(ln)
            except ValueError:
                reject(400, "Content-Length 无效。")
                return
            if ln <= 0:
                reject(400, "请求体为空。")
                return
            if ln > CFG["max_body"]:
                # 把请求体读掉再回 413，避免客户端还在发送时被断开而只看到网络错误
                if ln <= 64 * 1024 * 1024:
                    remaining = ln
                    try:
                        while remaining > 0:
                            chunk = self.rfile.read(min(65536, remaining))
                            if not chunk:
                                break
                            remaining -= len(chunk)
                    except Exception:
                        pass
                reject(413, "请求体过大（上限 %s）。" % _human(CFG["max_body"]))
                return
            raw = self.rfile.read(ln)
            try:
                payload = json.loads(raw.decode("utf-8"))
            except Exception:
                self._err(400, "请求不是合法的 JSON。")
                return
            try:
                job = _start_job(payload)
            except ApiError as e:
                self._err(400, str(e))
                return
            with JOBS_LOCK:
                snap = _snapshot(job)
            self._json(200, {"ok": True, "job": snap})
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
            pass
        except Exception as e:  # noqa: BLE001
            traceback.print_exc()
            try:
                self._err(500, "服务器内部错误：%s" % e)
            except Exception:
                pass


class Server(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = (os.name != "nt")  # Windows 下 SO_REUSEADDR 会允许重复绑定同一端口


def serve(args):
    root = os.path.abspath(args.out_root)
    jobs_dir = os.path.join(root, "jobs")
    try:
        os.makedirs(jobs_dir, exist_ok=True)
    except OSError as e:
        raise SystemExit("无法创建输出目录 %s：%s" % (jobs_dir, e))
    CFG["root"] = root
    CFG["jobs_dir"] = jobs_dir
    CFG["keep"] = args.keep
    if args.receiver:
        CFG["receiver"] = args.receiver
    CFG["host_local"] = args.host in ("127.0.0.1", "localhost", "::1")
    if not os.path.isfile(CFG["html_path"]):
        raise SystemExit("找不到界面文件：%s（请确认 webui.py 与 webui.html 在同一目录）" % CFG["html_path"])

    _load_history()

    httpd = None
    last_err = None
    for port in range(args.port, args.port + 20):
        try:
            httpd = Server((args.host, port), Handler)
            break
        except OSError as e:
            last_err = e
            if getattr(e, "errno", None) in (errno.EADDRINUSE, errno.EACCES, 10048, 10013):
                continue
            raise SystemExit("无法监听 %s:%d：%s" % (args.host, port, e))
    if httpd is None:
        raise SystemExit("端口 %d-%d 均无法监听：%s" % (args.port, args.port + 19, last_err))

    port = httpd.server_address[1]
    shown_host = "127.0.0.1" if args.host in ("0.0.0.0", "::", "") else args.host
    url = "http://%s:%d/" % (shown_host, port)

    print("== AirBridge 发送端 Web 界面 ==")
    print("访问地址  : %s" % url)
    if args.host not in ("127.0.0.1", "localhost"):
        print("监听范围  : %s（注意：同网段其他机器也能打开此页面，请仅在可信环境使用）" % args.host)
    else:
        print("监听范围  : 仅本机 127.0.0.1（局域网其他机器访问不到）")
    print("输出目录  : %s" % jobs_dir)
    print("历史记录  : %d 条（保留最近 %d 条）" % (len(JOBS), args.keep))
    print("停止方式  : 按 Ctrl+C")
    print("提示      : 本服务不联网、不上传任何数据；产物只写在本机磁盘。")
    sys.stdout.flush()

    if not args.no_open:
        threading.Timer(0.6, lambda: _open_browser(url)).start()

    try:
        httpd.serve_forever(poll_interval=0.3)
    except KeyboardInterrupt:
        print("\n已停止。")
    finally:
        try:
            httpd.server_close()
        except Exception:
            pass


def _open_browser(url):
    try:
        webbrowser.open(url)
    except Exception:
        pass


def main(argv=None):
    ap = argparse.ArgumentParser(
        description="AirBridge 发送端本地 Web 界面（纯标准库，仅本机访问）",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="示例：\n  python webui.py\n  python webui.py --port 9000 --no-open\n  python webui.py --out-root D:\\airbridge_web")
    ap.add_argument("--port", type=int, default=8765, help="监听端口（默认 8765，被占用时自动向后顺延）")
    ap.add_argument("--host", default="127.0.0.1", help="监听地址（默认 127.0.0.1，仅本机）")
    ap.add_argument("--out-root", default=os.path.join(os.getcwd(), "airbridge_web_out"), help="产物根目录（默认 ./airbridge_web_out）")
    ap.add_argument("--keep", type=int, default=30, help="保留最近多少个生成结果（默认 30，0 表示不清理）")
    ap.add_argument("--receiver", default=ab.DEFAULT_RECEIVER_URL,
                    help="接收页地址（写入播放页与页面提示文字；也可用环境变量 AIRBRIDGE_RECEIVER 指定）")
    ap.add_argument("--no-open", action="store_true", help="启动后不自动打开浏览器")
    args = ap.parse_args(argv)
    serve(args)
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except KeyboardInterrupt:
        sys.exit(130)
