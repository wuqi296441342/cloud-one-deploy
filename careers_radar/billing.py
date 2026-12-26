# -*- coding: utf-8 -*-
"""Careers Radar 收款→自动发 Key（Lemon Squeezy Webhook，零依赖）。

配置 data/billing.json（不进 git）：
{
  "webhook_secret": "从 Lemon Squeezy Settings -> Webhooks 复制",
  "variants": {"123456": 10000, "123457": 50000},
  "pricing": [
    {"name": "Pro 月付", "price": "$19/mo", "quota": 10000},
    {"name": "Team 月付", "price": "$79/mo", "quota": 50000}
  ],
  "checkout_url": "https://xxx.lemonsqueezy.com/checkout/buy/..."
}

Lemon Squeezy 支付成功后 POST /v1/webhooks/lemonsqueezy，
带 X-Signature: sha256=<HMAC_SHA256(webhook_secret, raw_body)>，
验签通过即自动调用 server.genkey() 生成客户 API Key，并记入 data/customers.json。
"""
import datetime as dt
import hashlib
import hmac
import json
import os
import sys

import server

ROOT = os.path.dirname(os.path.abspath(__file__))
CONFIG_FILE = os.path.join(ROOT, "data", "billing.json")
CUSTOMERS_FILE = os.path.join(ROOT, "data", "customers.json")
ORDERS_FILE = os.path.join(ROOT, "data", "orders.jsonl")

DEFAULT_CONFIG = {
    "webhook_secret": "",
    "variants": {},
    "pricing": [
        {"name": "Pro 月付", "price": "$19/mo", "quota": 10000},
        {"name": "Team 月付", "price": "$79/mo", "quota": 50000},
    ],
    "checkout_url": "",
}


def load_config():
    try:
        d = json.load(open(CONFIG_FILE, encoding="utf-8"))
    except Exception:
        d = {}
    out = dict(DEFAULT_CONFIG)
    out.update(d)
    return out


def save_config(cfg):
    os.makedirs(os.path.dirname(CONFIG_FILE), exist_ok=True)
    t = CONFIG_FILE + ".tmp"
    open(t, "w", encoding="utf-8").write(json.dumps(cfg, ensure_ascii=False, indent=2))
    os.replace(t, CONFIG_FILE)


def sign(raw, secret):
    """返回 Lemon Squeezy 格式的签名头值。"""
    if isinstance(raw, str):
        raw = raw.encode("utf-8")
    return "sha256=" + hmac.new(secret.encode("utf-8"), raw, hashlib.sha256).hexdigest()


def verify(raw, sig_header, secret):
    """恒定时间验签；未配置 secret 时一律拒绝。"""
    if not secret or not sig_header:
        return False
    expect = sign(raw, secret)
    got = sig_header.strip()
    return hmac.compare_digest(expect, got) or hmac.compare_digest(expect.split("=", 1)[-1], got.split("=", 1)[-1])


def _load_customers():
    try:
        return json.load(open(CUSTOMERS_FILE, encoding="utf-8"))
    except Exception:
        return {}


def _save_customers(d):
    os.makedirs(os.path.dirname(CUSTOMERS_FILE), exist_ok=True)
    t = CUSTOMERS_FILE + ".tmp"
    open(t, "w", encoding="utf-8").write(json.dumps(d, ensure_ascii=False, indent=2))
    os.replace(t, CUSTOMERS_FILE)


def handle_webhook(raw_body, sig_header, secret=None):
    """验签 + 解析订单 + 自动发 Key。返回 (http_status, dict)。"""
    cfg = load_config()
    sec = secret if secret is not None else cfg.get("webhook_secret", "")
    if not verify(raw_body, sig_header, sec):
        return 401, {"error": "invalid signature"}
    try:
        payload = json.loads(raw_body)
    except Exception:
        return 400, {"error": "invalid json"}

    event = payload.get("event", "")
    if event not in ("order_created", "subscription_created", "subscription_updated", "license_key_created"):
        return 200, {"ok": True, "ignored": event}

    attrs = (payload.get("data") or {}).get("attributes") or {}
    email = (attrs.get("user_email") or "").strip()
    variant_id = str(attrs.get("variant_id") or "")
    order_id = str(attrs.get("order_id") or attrs.get("subscription_id") or payload.get("data", {}).get("id", ""))
    quota = cfg.get("variants", {}).get(variant_id, 10000)

    customers = _load_customers()
    # 同一订单重复推送不重复发 Key
    for rec in customers.values():
        if rec.get("order_id") and rec["order_id"] == order_id:
            return 200, {"ok": True, "existing": True, "email": rec.get("email")}

    label = email or ("order:" + order_id)
    key = server.genkey(quota, label=label)
    rec = {
        "key": key,
        "email": email,
        "order_id": order_id,
        "variant_id": variant_id,
        "quota": quota,
        "event": event,
        "issued_at": dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
    }
    customers[email or key] = rec
    _save_customers(customers)
    os.makedirs(os.path.dirname(ORDERS_FILE), exist_ok=True)
    with open(ORDERS_FILE, "a", encoding="utf-8") as f:
        f.write(json.dumps(rec, ensure_ascii=False) + "\n")
    return 200, {"ok": True, "issued": True, "quota": quota, "email": email}


def pricing():
    cfg = load_config()
    return {"pricing": cfg["pricing"], "checkout_url": cfg["checkout_url"], "free_daily": server.FREE_DAILY}


def demo():
    """本地自签一条 order_created 验证全链路，测试完清理临时数据。"""
    secret = "demo_secret_only"
    body = json.dumps({
        "event": "order_created",
        "data": {"id": "demo-order-1", "attributes": {
            "user_email": "demo@example.com", "variant_id": "123456", "order_id": "demo-order-1"}}
    }, ensure_ascii=False)
    sig = sign(body, secret)

    status, res = handle_webhook(body, "sha256=deadbeef", secret)
    assert status == 401, ("bad signature should fail", status, res)

    status, res = handle_webhook(body, sig, secret)
    assert status == 200 and res.get("issued") is True, res
    key = _load_customers()["demo@example.com"]["key"]
    assert key in server._load(server.KEYS_FILE, {}), "key not in keys.json"

    status, res2 = handle_webhook(body, sig, secret)
    assert status == 200 and res2.get("existing") is True, res2

    # 清理 demo 数据
    keys = server._load(server.KEYS_FILE, {})
    keys.pop(key, None)
    server._save(server.KEYS_FILE, keys)
    cust = _load_customers()
    cust.pop("demo@example.com", None)
    _save_customers(cust)
    if os.path.exists(ORDERS_FILE):
        lines = [l for l in open(ORDERS_FILE, encoding="utf-8") if "demo@example.com" not in l]
        open(ORDERS_FILE, "w", encoding="utf-8").writelines(lines)
    print("PASS billing demo: bad sig rejected / paid order -> auto key / duplicate ignored / cleanup")


if __name__ == "__main__":
    if len(sys.argv) > 1 and sys.argv[1] == "demo":
        demo()
    elif len(sys.argv) > 1 and sys.argv[1] == "init":
        cfg = load_config()
        save_config(cfg)
        print("wrote", CONFIG_FILE)
    else:
        print(json.dumps(pricing(), ensure_ascii=False, indent=2))
