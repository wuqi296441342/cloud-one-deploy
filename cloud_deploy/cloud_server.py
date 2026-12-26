#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Cloud One — 单进程单端口云部署，一次托管两个收费服务（零第三方依赖）。

路由（全部兼容原有接口路径）：
  /health                        统一健康
  /api/v1/health|pricing|jobs|... Careers Radar 招聘 API（免费100次/天 + 付费 Key）
  /v1/...                        同上别名（兼容原文档）
  /feed/health                   TechJobs Feed 发货服务健康
  /feed/get?token=...            客户凭链接取月度 zip
  /feed/webhook                  Lemon Squeezy 支付回调 → 自动发链接
  /get?token=...  /webhook       同上别名（兼容原文档）

云上重启不失效：
  LEMONSQUEEZY_SECRET  两个服务的 webhook 签名密钥（统一一个）
  PUBLIC_BASE          对外域名，如 https://xxx.onrender.com（用于拼下载链接）
  CLOUD_API_KEYS       JSON 字符串 {"cr_xxx": {"quota":10000,...}}，启动时写回 keys.json
  PORT                 云端口（Render 默认 10000）
"""
import importlib.util
import json
import os
import sys
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

HERE = os.path.dirname(os.path.abspath(__file__))
PROJECT = os.path.dirname(HERE)
CR_DIR = os.path.join(PROJECT, "careers_radar")
TJ_DIR = os.path.join(PROJECT, "jobs_dataset")
# 子目录放前面：让 server.py 里的 import careers_radar 解析到核心模块 careers_radar.py
for p in (CR_DIR, TJ_DIR, PROJECT):
    if p not in sys.path:
        sys.path.insert(0, p)


def _load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


import careers_radar as cr
api_server = _load("cr_api_server", os.path.join(CR_DIR, "server.py"))
billing = _load("cr_billing", os.path.join(CR_DIR, "billing.py"))
feed = _load("tj_delivery", os.path.join(TJ_DIR, "delivery.py"))

SECRET = os.environ.get("LEMONSQUEEZY_SECRET", "")
PUBLIC_BASE = (os.environ.get("PUBLIC_BASE") or "").rstrip("/")


def _apply_cloud_env():
    """把云环境变量注入两个服务，保证重启后密钥/下载基址/付费 Key 不失效。"""
    if SECRET:
        _bc = billing.load_config()
        _bc["webhook_secret"] = SECRET
        billing.load_config = lambda c=_bc: c
    orig_conf = feed.conf

    def _feed_conf():
        d = orig_conf()
        if SECRET:
            d["webhook_secret"] = SECRET
        if PUBLIC_BASE:
            d["download_base"] = PUBLIC_BASE
        return d
    feed.conf = _feed_conf
    raw_keys = os.environ.get("CLOUD_API_KEYS", "").strip()
    if raw_keys:
        try:
            keys = json.loads(raw_keys)
            old = api_server._load(api_server.KEYS_FILE, {})
            old.update(keys)
            api_server._save(api_server.KEYS_FILE, old)
        except Exception as e:
            print("CLOUD_API_KEYS ignored:", e, file=sys.stderr)


_apply_cloud_env()


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    # 招聘 API 的 Handler.do_GET/do_POST 直接调用 self._send，这里补齐同款实现
    _send = api_server.Handler._send

    def _json(self, code, obj):
        b = json.dumps(obj, ensure_ascii=False).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(b)))
        self.send_header("Access-Control-Allow-Origin", "*")
        self.end_headers()
        self.wfile.write(b)

    def do_GET(self):
        u = urllib.parse.urlparse(self.path)
        p = u.path.rstrip("/") or "/"
        q = urllib.parse.parse_qs(u.query)
        if p == "/health":
            return self._json(200, {"ok": True, "service": "cloud-one",
                                    "products": ["Careers Radar API", "TechJobs Feed"],
                                    "base": PUBLIC_BASE or "local"})
        if p.startswith("/api/v1/"):
            self.path = self.path[len("/api"):]
            return api_server.Handler.do_GET(self)
        if p.startswith("/v1/"):
            return api_server.Handler.do_GET(self)
        if p in ("/feed/health", "/feed"):
            return self._json(200, {"ok": True, "product": "TechJobs Feed",
                                    "snapshots": sorted(os.listdir(feed.DIST))
                                    if os.path.isdir(feed.DIST) else []})
        if p == "/feed/get" or p == "/get":
            cfg = feed.conf()
            token = (q.get("token") or [""])[0]
            payload, err = feed.verify_token(token, cfg)
            if not payload:
                return self._json(403, {"error": err})
            zp = os.path.join(feed.DIST, payload["month"], "techjobs_feed_%s.zip" % payload["month"])
            if not os.path.isfile(zp):
                return self._json(404, {"error": "该月快照不存在"})
            data = open(zp, "rb").read()
            self.send_response(200)
            self.send_header("Content-Type", "application/zip")
            self.send_header("Content-Disposition",
                             'attachment; filename="techjobs_feed_%s.zip"' % payload["month"])
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)
            return
        return self._json(404, {"error": "not found", "path": p})

    def do_POST(self):
        u = urllib.parse.urlparse(self.path)
        p = u.path.rstrip("/") or "/"
        n = int(self.headers.get("Content-Length") or 0)
        raw = self.rfile.read(n)
        sig = self.headers.get("X-Signature", "")
        if p == "/api/v1/webhooks/lemonsqueezy":
            self.path = self.path[len("/api"):]
            return api_server.Handler.do_POST(self)
        if p == "/v1/webhooks/lemonsqueezy":
            return api_server.Handler.do_POST(self)
        if p in ("/feed/webhook", "/webhook"):
            cfg = feed.conf()
            ok, res = feed.handle_webhook(raw, sig, cfg)
            return self._json(200 if ok else 403, {"ok": ok, "result": res})
        return self._json(404, {"error": "not found", "path": p})


def main():
    port = int(os.environ.get("PORT", "8765"))
    host = os.environ.get("HOST", "0.0.0.0")
    print("Cloud One -> http://%s:%d/health" % (host, port), flush=True)
    ThreadingHTTPServer((host, port), Handler).serve_forever()


if __name__ == "__main__":
    main()
