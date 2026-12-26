#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""TechJobs Feed — 自动发货（付款成功 → 生成下载链接 → 客户自助取包）。

零依赖。本机跑 serve 即可当发货服务器；也可把 handle_webhook() 挂到任意收款平台。

用法：
  python delivery.py init                          # 生成 data/delivery.json 模板
  python delivery.py serve --port 18770             # 启动发货服务器（GET /get?token=...）
  python delivery.py issue --email a@b.com --plan monthly --month 2026-12
  python delivery.py verify --token <token>
  python delivery.py webhook --file payload.json --signature <hex>   # 平台回调验签并自动发货
  python delivery.py demo                          # 本地演示：付款→发链接→取包
"""
import argparse
import base64
import datetime as dt
import hashlib
import hmac
import json
import os
import secrets
import sys
import time
import urllib.parse
from http.server import BaseHTTPRequestHandler, HTTPServer

ROOT = os.path.dirname(os.path.abspath(__file__))
DATA = os.path.join(ROOT, "data")
DIST = os.path.join(ROOT, "dist")
CONF = os.path.join(DATA, "delivery.json")
ORDERS = os.path.join(DATA, "orders.jsonl")

DEFAULT = {
    "webhook_secret": "",          # Lemon Squeezy / Gumroad 的签名密钥
    "download_base": "http://127.0.0.1:18770",
    "token_ttl_hours": 72,
    "plans": {"monthly": {"months": 1, "price_usd": 19},
              "annual": {"months": 12, "price_usd": 99},
              "team": {"months": 12, "price_usd": 299}},
}


def conf():
    if not os.path.isfile(CONF):
        return dict(DEFAULT)
    d = dict(DEFAULT)
    d.update(json.load(open(CONF, encoding="utf-8")))
    return d


def _b64(b):
    return base64.urlsafe_b64encode(b).decode().rstrip("=")


def _unb64(s):
    return base64.urlsafe_b64decode(s + "=" * (-len(s) % 4))


def sign(payload_b64, secret):
    return hmac.new(secret.encode(), payload_b64.encode(), hashlib.sha256).hexdigest()


def make_token(email, plan, month, cfg=None, ttl_hours=None):
    cfg = cfg or conf()
    secret = cfg["webhook_secret"] or "local-demo-secret"
    p = {"email": email, "plan": plan, "month": month,
         "exp": int(time.time()) + int(ttl_hours or cfg["token_ttl_hours"]) * 3600,
         "nonce": secrets.token_hex(6)}
    body = _b64(json.dumps(p, separators=(",", ":")).encode())
    return body + "." + sign(body, secret)


def verify_token(tok, cfg=None):
    cfg = cfg or conf()
    secret = cfg["webhook_secret"] or "local-demo-secret"
    try:
        body, sig = tok.split(".", 1)
        if not hmac.compare_digest(sig, sign(body, secret)):
            return None, "签名不对"
        p = json.loads(_unb64(body))
        if p.get("exp", 0) < time.time():
            return None, "链接已过期"
        if p.get("plan") not in cfg["plans"]:
            return None, "套餐无效"
        return p, ""
    except Exception as e:
        return None, "token 格式错: %s" % e


def append_order(rec):
    with open(ORDERS, "a", encoding="utf-8") as f:
        f.write(json.dumps(rec, ensure_ascii=False) + "\n")


def orders():
    if not os.path.isfile(ORDERS):
        return []
    return [json.loads(l) for l in open(ORDERS, encoding="utf-8") if l.strip()]


def issue(email, plan, month, order_id=""):
    cfg = conf()
    month = month or dt.date.today().strftime("%Y-%m")
    if not os.path.isfile(os.path.join(DIST, month, "techjobs_feed_%s.zip" % month)):
        raise SystemExit("该月快照不存在，先跑 build_dataset.py snapshot --month %s" % month)
    # 同一订单不重复发货
    if order_id and any(o.get("order_id") == order_id for o in orders()):
        return {"duplicate": True, "order_id": order_id}
    tok = make_token(email, plan, month, cfg)
    rec = {"order_id": order_id or secrets.token_hex(6), "email": email, "plan": plan,
           "month": month, "issued_at": dt.datetime.now().isoformat(timespec="seconds"),
           "url": cfg["download_base"].rstrip("/") + "/get?token=" + tok}
    append_order(rec)
    return rec


def handle_webhook(raw_bytes, signature, cfg=None):
    """收款平台回调：验签 → 解析订单 → 自动发货。返回 (ok, 结果)。"""
    cfg = cfg or conf()
    secret = cfg["webhook_secret"]
    if secret:
        expect = hmac.new(secret.encode(), raw_bytes, hashlib.sha256).hexdigest()
        if not signature or not hmac.compare_digest(expect, signature.lower().replace("sha256=", "")):
            return False, {"error": "签名校验失败"}
    try:
        d = json.loads(raw_bytes)
    except Exception:
        return False, {"error": "payload 不是 JSON"}
    # 兼容 Lemon Squeezy / Gumroad 常见字段
    meta = d.get("meta", {}) or {}
    custom = meta.get("custom_data") or d.get("custom_data") or {}
    email = (d.get("user_email") or d.get("email") or custom.get("email") or "").strip()
    order_id = str(d.get("order_id") or d.get("id") or (d.get("data") or {}).get("id") or "")
    plan = (custom.get("plan") or d.get("plan") or "monthly").strip().lower()
    if plan not in cfg["plans"]:
        plan = "monthly"
    if not email:
        return False, {"error": "缺 email，无法发货"}
    month = dt.date.today().strftime("%Y-%m")
    return True, issue(email, plan, month, order_id)


def serve(port):
    cfg = conf()
    class H(BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def do_GET(self):
            u = urllib.parse.urlparse(self.path)
            q = urllib.parse.parse_qs(u.query)
            if u.path == "/health":
                return self._json(200, {"ok": True, "product": "TechJobs Feed",
                                        "snapshots": sorted(os.listdir(DIST)) if os.path.isdir(DIST) else []})
            if u.path != "/get":
                return self._json(404, {"error": "not found"})
            p, err = verify_token((q.get("token") or [""])[0], cfg)
            if not p:
                return self._json(403, {"error": err})
            zp = os.path.join(DIST, p["month"], "techjobs_feed_%s.zip" % p["month"])
            if not os.path.isfile(zp):
                return self._json(404, {"error": "该月快照不存在"})
            data = open(zp, "rb").read()
            self.send_response(200)
            self.send_header("Content-Type", "application/zip")
            self.send_header("Content-Disposition", 'attachment; filename="techjobs_feed_%s.zip"' % p["month"])
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def do_POST(self):
            if self.path.rstrip("/") != "/webhook":
                return self._json(404, {"error": "not found"})
            n = int(self.headers.get("Content-Length") or 0)
            raw = self.rfile.read(n)
            sig = self.headers.get("X-Signature", "")
            ok, res = handle_webhook(raw, sig, cfg)
            return self._json(200 if ok else 403, {"ok": ok, "result": res})

        def _json(self, code, obj):
            b = json.dumps(obj, ensure_ascii=False).encode()
            self.send_response(code)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(b)))
            self.end_headers()
            self.wfile.write(b)
    print("发货服务器 http://127.0.0.1:%d  (Ctrl+C 停)" % port)
    HTTPServer(("127.0.0.1", port), H).serve_forever()


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("cmd", choices=["init", "serve", "issue", "verify", "webhook", "demo"])
    ap.add_argument("--port", type=int, default=18770)
    ap.add_argument("--email", default="buyer@example.com")
    ap.add_argument("--plan", default="monthly")
    ap.add_argument("--month")
    ap.add_argument("--order-id", default="")
    ap.add_argument("--token", default="")
    ap.add_argument("--file")
    ap.add_argument("--signature", default="")
    a = ap.parse_args()
    if a.cmd == "init":
        if os.path.isfile(CONF):
            print("已存在:", CONF)
        else:
            open(CONF, "w", encoding="utf-8").write(json.dumps(DEFAULT, ensure_ascii=False, indent=2))
            print("已生成模板:", CONF, "（填 webhook_secret 与 download_base 后启用验签）")
    elif a.cmd == "serve":
        serve(a.port)
    elif a.cmd == "issue":
        print(json.dumps(issue(a.email, a.plan, a.month, a.order_id), ensure_ascii=False, indent=2))
    elif a.cmd == "verify":
        p, err = verify_token(a.token)
        print(json.dumps({"payload": p, "error": err}, ensure_ascii=False, indent=2))
    elif a.cmd == "webhook":
        raw = open(a.file, "rb").read() if a.file else sys.stdin.buffer.read()
        ok, res = handle_webhook(raw, a.signature)
        print(json.dumps({"ok": ok, "result": res}, ensure_ascii=False, indent=2))
    elif a.cmd == "demo":
        cfg = conf()
        m = dt.date.today().strftime("%Y-%m")
        tok = make_token("demo@buyer.com", "monthly", m, cfg)
        p, err = verify_token(tok, cfg)
        bad = tok[:-1] + ("0" if tok[-1] != "0" else "1")
        p2, err2 = verify_token(bad, cfg)
        exp = make_token("demo@buyer.com", "monthly", m, cfg, ttl_hours=-1)
        p3, err3 = verify_token(exp, cfg)
        print(json.dumps({"有效": p, "伪造被拒": err2 or p2, "过期被拒": err3 or p3},
                         ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
