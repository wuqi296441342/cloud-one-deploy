# -*- coding: utf-8 -*-
"""Careers Radar — 公司官网/ATS 公开招聘统一 JSON 数据源（M-004 试点 MVP）。

零依赖、纯标准库。数据源全部是公开招聘板公开接口：
  Greenhouse / Lever / Ashby / Remotive
产出统一 schema 的岗位列表，供 HTTP JSON API 与 MCP Server 调用。

用法：
  python careers_radar.py sync
  python careers_radar.py search --q engineer --remote --limit 10
  python careers_radar.py serve --port 8765
"""
import argparse
import datetime as dt
import json
import os
import re
import sys
import time
import urllib.parse
import urllib.request

ROOT = os.path.dirname(os.path.abspath(__file__))
DATA = os.path.join(ROOT, "data")
CACHE = os.path.join(DATA, "cache.json")
TTL = 1800  # 30 分钟
UA = {"User-Agent": "CareersRadar/1.0 (+public ATS job boards)"}

# key: (provider, board identifier, display name)
COMPANIES = {
    "stripe": ("greenhouse", "stripe", "Stripe"),
    "datadog": ("greenhouse", "datadog", "Datadog"),
    "airbnb": ("greenhouse", "airbnb", "Airbnb"),
    "linear": ("ashby", "linear", "Linear"),
    "notion": ("ashby", "notion", "Notion"),
    "toptal": ("lever", "toptal", "Toptal"),
    "remotive": ("remotive", "", "Remotive (Remote Aggregator)"),
}

PROVIDER_URL = {
    "greenhouse": "https://boards-api.greenhouse.io/v1/boards/{board}/jobs",
    "lever": "https://api.lever.co/v0/postings/{board}?mode=json",
    "ashby": "https://api.ashbyhq.com/posting-api/job-board/{board}",
    "remotive": "https://remotive.com/api/remote-jobs?limit=100",
}

REMOTE_RE = re.compile(r"remote|anywhere|global|work from home|distributed", re.I)
SALARY_RE = re.compile(r"(\$\s?\d{2,3}[kK](?:\s?-\s?\$?\d{2,3}[kK])?|\$\s?\d{3,6}(?:,\d{3})?(?:\s?-\s?\$\s?\d{3,6}(?:,\d{3})?)?)")


def _get(url, timeout=12):
    req = urllib.request.Request(url, headers=UA)
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read().decode("utf-8", "replace"))


def _text(v):
    if isinstance(v, dict):
        return str(v.get("name") or v.get("value") or "")
    if isinstance(v, list):
        return ", ".join(_text(x) for x in v if x)
    return "" if v is None else str(v)


def _ts(v):
    if v is None:
        return ""
    if isinstance(v, (int, float)):
        v = v / 1000.0 if v > 1e11 else v
        return dt.datetime.fromtimestamp(v, dt.timezone.utc).isoformat()
    return str(v)


def _salary(text):
    m = SALARY_RE.search(text or "")
    return m.group(1) if m else ""


def _norm(provider, company, display, raw):
    loc, title, url, pub, upd, dept, ctype, desc, salary = "", "", "", "", "", "", "", "", ""
    remote = False
    if provider == "greenhouse":
        title = _text(raw.get("title"))
        loc = _text(raw.get("location"))
        url = _text(raw.get("absolute_url"))
        pub = _ts(raw.get("first_published"))
        upd = _ts(raw.get("updated_at"))
        dept = _text(raw.get("departments"))
        desc = _text(raw.get("content"))
    elif provider == "lever":
        cat = raw.get("categories") or {}
        title = _text(raw.get("text"))
        loc = _text(cat.get("location"))
        dept = _text(cat.get("department"))
        ctype = _text(cat.get("commitment"))
        url = _text(raw.get("hostedUrl"))
        pub = _ts(raw.get("createdAt"))
        desc = _text(raw.get("descriptionPlain"))
    elif provider == "ashby":
        title = _text(raw.get("title"))
        loc = _text(raw.get("location"))
        dept = _text(raw.get("department"))
        ctype = _text(raw.get("employmentType"))
        url = _text(raw.get("jobUrl"))
        pub = _ts(raw.get("publishedAt"))
        remote = bool(raw.get("isRemote")) or _text(raw.get("workplaceType")).lower() == "remote"
        desc = _text(raw.get("descriptionHtml"))
        salary = _text(raw.get("compensationTierSummary"))
    elif provider == "remotive":
        title = _text(raw.get("title"))
        display = _text(raw.get("company_name")) or display
        loc = _text(raw.get("candidate_required_location")) or "Remote"
        dept = _text(raw.get("category"))
        url = _text(raw.get("url"))
        pub = _ts(raw.get("publication_date"))
        remote = True
        salary = _text(raw.get("salary"))
        desc = _text(raw.get("description"))
    remote = remote or bool(REMOTE_RE.search(loc + " " + title + " " + ctype))
    if not salary:
        salary = _salary(desc)
    return {
        "id": "%s:%s" % (company, (raw.get("id") or raw.get("gh_jid") or abs(hash(url)))),
        "company": display,
        "board": company,
        "source": provider,
        "title": title,
        "location": loc,
        "remote": remote,
        "department": dept,
        "employment_type": ctype,
        "url": url,
        "published_at": pub,
        "updated_at": upd,
        "salary": salary,
    }


def fetch_board(company, timeout=12):
    provider, board, display = COMPANIES[company]
    data = _get(PROVIDER_URL[provider].format(board=board), timeout=timeout)
    arr = data.get("jobs", []) if isinstance(data, dict) else data
    if isinstance(arr, dict):
        arr = arr.get("jobs", [])
    return [_norm(provider, company, display, x) for x in arr if isinstance(x, dict)]


def load_cache():
    if not os.path.isfile(CACHE):
        return None
    try:
        d = json.load(open(CACHE, encoding="utf-8"))
        if time.time() - d.get("fetched_at", 0) < TTL:
            return d
    except Exception:
        pass
    return None


def sync(companies=None, force=False, timeout=12):
    if not force:
        c = load_cache()
        if c and (not companies or set(companies).issubset(set(c.get("boards", {})))):
            return c
    names = companies or list(COMPANIES)
    boards, errors, all_jobs = {}, {}, []
    for name in names:
        if name not in COMPANIES:
            errors[name] = "unknown board"
            continue
        try:
            rows = fetch_board(name, timeout=timeout)
            boards[name] = len(rows)
            all_jobs.extend(rows)
        except Exception as e:
            errors[name] = "%s: %s" % (type(e).__name__, str(e)[:120])
    # 去重（同一 url 或同一 id）
    seen, jobs = set(), []
    for j in all_jobs:
        k = j["url"] or j["id"]
        if k in seen:
            continue
        seen.add(k)
        jobs.append(j)
    jobs.sort(key=lambda x: x.get("published_at") or "", reverse=True)
    d = {"fetched_at": time.time(), "boards": boards, "errors": errors, "jobs": jobs}
    os.makedirs(DATA, exist_ok=True)
    tmp = CACHE + ".tmp"
    open(tmp, "w", encoding="utf-8").write(json.dumps(d, ensure_ascii=False))
    os.replace(tmp, CACHE)
    return d


def search(jobs, q="", location="", remote=False, company="", department="", limit=20, offset=0):
    ql = q.lower().strip()
    ll = location.lower().strip()
    dl = department.lower().strip()
    out = []
    for j in jobs:
        if remote and not j.get("remote"):
            continue
        if company and company.lower() not in (j.get("company", "") + " " + j.get("board", "")).lower():
            continue
        if ql and ql not in (j.get("title", "") + " " + j.get("department", "") + " " + j.get("location", "")).lower():
            continue
        if ll and ll not in j.get("location", "").lower():
            continue
        if dl and dl not in j.get("department", "").lower():
            continue
        out.append(j)
    return {"total": len(out), "offset": offset, "count": min(max(limit, 0), max(len(out) - offset, 0)),
            "jobs": out[offset:offset + max(limit, 0)]}


def main():
    ap = argparse.ArgumentParser(description="Careers Radar — 公开招聘统一数据源")
    sub = ap.add_subparsers(dest="cmd")
    p_sync = sub.add_parser("sync", help="刷新全部公开招聘源并写本地缓存")
    p_sync.add_argument("--force", action="store_true")
    p_sync.add_argument("--company", nargs="*")
    p_search = sub.add_parser("search", help="搜索岗位")
    p_search.add_argument("--q", default="")
    p_search.add_argument("--location", default="")
    p_search.add_argument("--remote", action="store_true")
    p_search.add_argument("--company", default="")
    p_search.add_argument("--department", default="")
    p_search.add_argument("--limit", type=int, default=10)
    sub.add_parser("companies", help="列出已接入招聘源")
    a = ap.parse_args()
    if a.cmd == "companies":
        for k, v in COMPANIES.items():
            print("%-12s %-12s %s" % (k, v[0], v[2]))
        return 0
    d = sync(a.company if a.cmd == "sync" and a.company else None, force=(a.cmd == "sync" and a.force))
    if a.cmd == "sync":
        print("岗位总数:", len(d["jobs"]), "抓取时间:", dt.datetime.fromtimestamp(d["fetched_at"]).strftime("%Y-%m-%d %H:%M:%S"))
        print("各源:", json.dumps(d["boards"], ensure_ascii=False))
        if d["errors"]:
            print("失败:", json.dumps(d["errors"], ensure_ascii=False))
        return 0
    r = search(d["jobs"], q=a.q, location=a.location, remote=a.remote, company=a.company,
               department=a.department, limit=a.limit)
    print("命中 %d 条，显示 %d 条" % (r["total"], r["count"]))
    for j in r["jobs"]:
        print("- [%s] %s | %s | %s%s | %s" % (
            j["company"], j["title"], j["location"] or "-",
            "远程 " if j["remote"] else "", j["department"] or "-", j["url"]))
    return 0


if __name__ == "__main__":
    sys.exit(main())
