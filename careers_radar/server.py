# -*- coding: utf-8 -*-
"""Careers Radar HTTP JSON API（按量计费预留，零依赖）。

  python server.py --port 8765
  python server.py genkey --quota 10000      # 生成一个客户 API Key

免费：100 次/天（按 X-API-Key 或客户端 IP 计）；付费 Key 在 data/keys.json 里管额度。
接口：/v1/health  /v1/companies  /v1/jobs  /v1/jobs/<id>  /v1/usage
"""
import argparse
import datetime as dt
import json
import os
import secrets
import sys
import threading
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import careers_radar as cr

ROOT = os.path.dirname(os.path.abspath(__file__))
KEYS_FILE = os.path.join(ROOT, "data", "keys.json")
USAGE_FILE = os.path.join(ROOT, "data", "usage.json")
FREE_DAILY = 100
_lock = threading.Lock()


def _load(path, default):
    try:
        return json.load(open(path, encoding="utf-8"))
    except Exception:
        return default


def _save(path, obj):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    t = path + ".tmp"
    open(t, "w", encoding="utf-8").write(json.dumps(obj, ensure_ascii=False, indent=2))
    os.replace(t, path)


def today():
    return dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%d")


def check_quota(key, ip):
    """返回 (allowed, info)。有 key 走付费额度，无 key 走免费当日额度。"""
    with _lock:
        day = today()
        keys = _load(KEYS_FILE, {})
        usage = _load(USAGE_FILE, {})
        if key and key in keys:
            rec = keys[key]
            if not rec.get("active", True):
                return False, {"error": "key disabled", "status": 403}
            if rec.get("day") != day:
                rec["day"] = day
                rec["used"] = 0
                keys[key] = rec
                _save(KEYS_FILE, keys)
            quota = int(rec.get("quota", FREE_DAILY))
            if rec["used"] >= quota:
                return False, {"error": "quota exceeded", "quota": quota, "used": rec["used"], "status": 429}
            rec["used"] += 1
            _save(KEYS_FILE, keys)
            return True, {"plan": "key", "quota": quota, "used": rec["used"], "remaining": quota - rec["used"]}
        bucket = "ip:" + ip
        rec = usage.get(bucket) or {"day": day, "used": 0}
        if rec["day"] != day:
            rec = {"day": day, "used": 0}
        if rec["used"] >= FREE_DAILY:
            return False, {"error": "free daily limit reached, pass X-API-Key", "quota": FREE_DAILY,
                           "used": rec["used"], "status": 429}
        rec["used"] += 1
        usage[bucket] = rec
        _save(USAGE_FILE, usage)
        return True, {"plan": "free", "quota": FREE_DAILY, "used": rec["used"], "remaining": FREE_DAILY - rec["used"]}


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def _send(self, code, obj):
        body = json.dumps(obj, ensure_ascii=False).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Access-Control-Allow-Origin", "*")
        self.end_headers()
        self.wfile.write(body)

    def do_POST(self):
        u = urllib.parse.urlparse(self.path)
        p = u.path.rstrip("/") or "/"
        if p == "/v1/webhooks/lemonsqueezy":
            import billing
            n = int(self.headers.get("Content-Length", "0") or 0)
            raw = self.rfile.read(n)
            sig = self.headers.get("X-Signature", "")
            code, obj = billing.handle_webhook(raw, sig)
            return self._send(code, obj)
        return self._send(404, {"error": "not found", "path": p})

    def do_GET(self):
        u = urllib.parse.urlparse(self.path)
        q = urllib.parse.parse_qs(u.query)
        one = lambda k, d="": (q.get(k) or [d])[0]
        ip = self.client_address[0]
        key = self.headers.get("X-API-Key", "").strip()
        p = u.path.rstrip("/") or "/"

        if p == "/v1/pricing":
            import billing
            return self._send(200, billing.pricing())
        if p == "/v1/health":
            d = cr.sync()
            return self._send(200, {"ok": True, "jobs": len(d["jobs"]), "boards": len(d["boards"]),
                                    "fetched_at": d["fetched_at"], "errors": len(d["errors"])})
        if p == "/v1/usage":
            return self._send(200, {"free_daily": FREE_DAILY, "today": today(), "has_key": bool(key)})

        allowed, info = check_quota(key, ip)
        if not allowed:
            return self._send(info.pop("status", 429), info)

        try:
            d = cr.sync()
            jobs = d["jobs"]
            if p == "/v1/companies":
                return self._send(200, {"companies": [
                    {"board": k, "provider": v[0], "name": v[2], "count": d["boards"].get(k, 0)}
                    for k, v in cr.COMPANIES.items()]})
            if p == "/v1/jobs":
                r = cr.search(jobs, q=one("q"), location=one("location"),
                              remote=one("remote", "").lower() in ("1", "true", "yes"),
                              company=one("company"), department=one("department"),
                              limit=min(int(one("limit", "20") or 20), 100),
                              offset=max(int(one("offset", "0") or 0), 0))
                r["quota"] = info
                r["fetched_at"] = d["fetched_at"]
                return self._send(200, r)
            if p.startswith("/v1/jobs/"):
                jid = urllib.parse.unquote(p[len("/v1/jobs/"):])
                for j in jobs:
                    if j["id"] == jid:
                        return self._send(200, {"job": j, "quota": info})
                return self._send(404, {"error": "job not found", "id": jid})
            return self._send(404, {"error": "not found", "path": p})
        except Exception as e:
            return self._send(500, {"error": "%s: %s" % (type(e).__name__, str(e)[:160])})


def genkey(quota, label=""):
    key = "cr_" + secrets.token_urlsafe(24)
    keys = _load(KEYS_FILE, {})
    keys[key] = {"quota": int(quota), "used": 0, "day": today(), "active": True, "label": label}
    _save(KEYS_FILE, keys)
    print(key)
    return key


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, default=8765)
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("action", nargs="?", choices=["serve", "genkey"])
    ap.add_argument("--quota", type=int, default=10000)
    ap.add_argument("--label", default="")
    a = ap.parse_args()
    if a.action == "genkey":
        return genkey(a.quota, a.label)
    print("Careers Radar API -> http://%s:%d/v1/jobs?q=engineer&remote=1" % (a.host, a.port))
    ThreadingHTTPServer((a.host, a.port), Handler).serve_forever()
    return 0


if __name__ == "__main__":
    sys.exit(main())
