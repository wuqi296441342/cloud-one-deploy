#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""TechJobs Feed — 垂直招聘数据集月度快照构建器（零依赖）。

数据源：careers_radar 抓取的 7 个公开 ATS（Stripe/Datadog/Airbnb/Notion/Linear/Toptal/Remotive）。
产出：可直接卖给买方/AI Agent 的 CSV + JSONL + 样例报告 + 变更日志 + 月度 zip 包。

用法：
  python build_dataset.py info                       # 看当前数据源统计
  python build_dataset.py snapshot                    # 生成本月快照（默认当前月）
  python build_dataset.py snapshot --month 2026-12    # 指定月份重跑
  python build_dataset.py snapshot --sync             # 先调 careers_radar 重新抓再出包
"""
import argparse
import csv
import datetime as dt
import hashlib
import json
import os
import re
import subprocess
import sys
import zipfile
from collections import Counter

ROOT = os.path.dirname(os.path.abspath(__file__))
DATA = os.path.join(ROOT, "data")
DIST = os.path.join(ROOT, "dist")
STATE = os.path.join(DATA, "state.json")
CACHE = os.path.normpath(os.path.join(ROOT, "..", "careers_radar", "data", "cache.json"))
RADAR = os.path.normpath(os.path.join(ROOT, "..", "careers_radar", "careers_radar.py"))
PY = sys.executable
SCHEMA_VERSION = 1

FIELDS = [
    "job_id", "company", "title", "location", "remote", "department",
    "employment_type", "source", "source_url", "published_at", "updated_at",
    "salary_raw", "salary_min", "salary_max", "salary_currency",
    "first_seen", "last_seen",
]


def _clean(v):
    return (str(v or "")).strip().replace("\r", " ").replace("\n", " ")


def _salary(text):
    """从薪资文本里抽最小/最大值与币种，抽不到就留空（不编数）。"""
    s = _clean(text)
    if not s:
        return "", "", "", ""
    cur = "USD" if "$" in s else ("EUR" if "€" in s else ("GBP" if "£" in s else ""))
    nums = [float(x.replace(",", "")) for x in re.findall(r"\d[\d,]*(?:\.\d+)?", s)]
    scale = 1000 if any(k in s.lower() for k in ("k", "千", "/yr", "year", "annual")) else 1
    nums = [n * scale for n in nums if n > 0]
    if not nums:
        return s, "", "", cur
    lo, hi = min(nums), max(nums)
    if "hr" in s.lower() or "hour" in s.lower() or "/h" in s.lower():
        return s, "", "", cur          # 时薪不折年薪，避免编数
    return s, str(int(lo)), str(int(hi)), cur


def load_jobs(sync=False):
    if sync and os.path.isfile(RADAR):
        subprocess.run([PY, RADAR, "sync", "--force"], check=False,
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    if not os.path.isfile(CACHE):
        raise SystemExit("数据源不存在：%s（先跑 careers_radar.py sync --force）" % CACHE)
    d = json.load(open(CACHE, encoding="utf-8"))
    rows = []
    for j in d.get("jobs", []):
        raw, lo, hi, cur = _salary(j.get("salary"))
        rows.append({
            "job_id": _clean(j.get("id")),
            "company": _clean(j.get("company")),
            "title": _clean(j.get("title")),
            "location": _clean(j.get("location")),
            "remote": "true" if j.get("remote") else "false",
            "department": _clean(j.get("department")),
            "employment_type": _clean(j.get("employment_type")),
            "source": _clean(j.get("source")),
            "source_url": _clean(j.get("url")),
            "published_at": _clean(j.get("published_at")),
            "updated_at": _clean(j.get("updated_at")),
            "salary_raw": raw,
            "salary_min": lo,
            "salary_max": hi,
            "salary_currency": cur,
            "first_seen": _clean(j.get("published_at"))[:10],
            "last_seen": dt.date.today().isoformat(),
        })
    # 去重：同一 job_id 只保留一条
    seen, uniq = set(), []
    for r in rows:
        if r["job_id"] in seen:
            continue
        seen.add(r["job_id"])
        uniq.append(r)
    uniq.sort(key=lambda r: (r["company"], r["title"], r["job_id"]))
    return uniq, d.get("fetched_at"), d.get("boards", {})


def read_state():
    if os.path.isfile(STATE):
        try:
            return json.load(open(STATE, encoding="utf-8"))
        except Exception:
            pass
    return {"schema_version": SCHEMA_VERSION, "last_month": "", "last_ids": [], "snapshots": []}


def write_state(st):
    tmp = STATE + ".tmp"
    open(tmp, "w", encoding="utf-8").write(json.dumps(st, ensure_ascii=False, indent=1))
    os.replace(tmp, STATE)


def report(rows, added, removed, month, boards):
    n = len(rows)
    comp = Counter(r["company"] for r in rows)
    dept = Counter(r["department"] or "未标注" for r in rows)
    src = Counter(r["source"] for r in rows)
    rem = sum(1 for r in rows if r["remote"] == "true")
    sal = sum(1 for r in rows if r["salary_min"])
    lines = [
        "# TechJobs Feed · %s 月度样例报告" % month,
        "",
        "本报告随数据集附送，用于让买方快速判断数据是否对得上自己的需求。",
        "",
        "## 本期规模",
        "",
        "- 岗位总数：**%d**（按 job_id 去重）" % n,
        "- 覆盖公司：**%d** 家；数据源：**%d** 个公开 ATS" % (len(comp), len(src)),
        "- 远程岗位：**%d**（%.1f%%）" % (rem, 100.0 * rem / n if n else 0),
        "- 带结构化薪资区间：**%d**（%.1f%%）" % (sal, 100.0 * sal / n if n else 0),
        "- 本期新增：**%d**；本期下架：**%d**" % (len(added), len(removed)),
        "",
        "## 公司分布 Top 10",
        "",
        "| 公司 | 岗位数 |", "|---|---|",
    ]
    for c, k in comp.most_common(10):
        lines.append("| %s | %d |" % (c, k))
    lines += ["", "## 部门热度 Top 10", "", "| 部门 | 岗位数 |", "|---|---|"]
    for c, k in dept.most_common(10):
        lines.append("| %s | %d |" % (c, k))
    lines += ["", "## 数据源", "", "| 源 | 岗位数 |", "|---|---|"]
    for c, k in src.most_common():
        lines.append("| %s | %d |" % (c, k))
    lines += [
        "", "## 本期新增（前 15 条）", "",
        "| 公司 | 职位 | 地点 |", "|---|---|---|",
    ]
    for r in added[:15]:
        lines.append("| %s | %s | %s |" % (r["company"], r["title"], r["location"] or "—"))
    lines += [
        "",
        "## 字段与口径",
        "",
        "- `job_id`：源站岗位唯一 ID，跨月稳定，可做增量对齐。",
        "- `salary_min/max`：仅在源站给出明确数字时填充，时薪与模糊文本只保留 `salary_raw`，不折算、不编数。",
        "- `remote`：源站标记为准；`first_seen` 取源站发布日期，`last_seen` 取本次快照日期。",
        "- 全部字段来自公开招聘页，无登录、无爬虫绕过、无个人信息。",
        "",
        "快照月份：%s" % month,
    ]
    return "\n".join(lines) + "\n"


SCHEMA_MD = """# TechJobs Feed · 数据字典（schema v1）

| 字段 | 类型 | 说明 |
|---|---|---|
| job_id | string | 源站岗位唯一 ID，跨月稳定，用于增量对齐 |
| company | string | 公司名（源站原始值，仅去空白） |
| title | string | 职位标题 |
| location | string | 地点原文 |
| remote | bool | 源站是否标记远程 |
| department | string | 部门/职能分类 |
| employment_type | string | 全职/兼职等 |
| source | string | ATS 来源（greenhouse/lever/ashby/remotive） |
| source_url | string | 岗位原始链接 |
| published_at / updated_at | ISO8601 | 源站发布/更新时间 |
| salary_raw | string | 源站薪资原文 |
| salary_min / salary_max | int | 仅明确数字时抽取，单位见 salary_currency |
| salary_currency | string | USD/EUR/GBP，识别不到留空 |
| first_seen | date | 首次出现日期（取源站发布日） |
| last_seen | date | 本次快照日期 |

交付格式：`jobs.csv`（UTF-8 BOM，Excel 直接打开）、`jobs.jsonl`（每行一条，供程序/Agent 读）、
`changelog.jsonl`（added/removed 事件）、`report.md`、`manifest.json`（条数 + SHA256）、
`techjobs_feed_<month>.zip`（整包）。
"""


def build(month=None, sync=False):
    month = month or dt.date.today().strftime("%Y-%m")
    rows, fetched, boards = load_jobs(sync)
    st = read_state()
    prev = set(st.get("last_ids", []))
    cur = {r["job_id"] for r in rows}
    added = [r for r in rows if r["job_id"] not in prev]
    removed_ids = sorted(prev - cur)
    out = os.path.join(DIST, month)
    os.makedirs(out, exist_ok=True)

    csvp = os.path.join(out, "jobs.csv")
    with open(csvp, "w", encoding="utf-8-sig", newline="") as f:
        w = csv.DictWriter(f, fieldnames=FIELDS)
        w.writeheader()
        w.writerows(rows)
    jsonp = os.path.join(out, "jobs.jsonl")
    with open(jsonp, "w", encoding="utf-8") as f:
        for r in rows:
            f.write(json.dumps(r, ensure_ascii=False) + "\n")
    chp = os.path.join(out, "changelog.jsonl")
    with open(chp, "w", encoding="utf-8") as f:
        for r in added:
            f.write(json.dumps({"event": "added", "job_id": r["job_id"],
                                "company": r["company"], "title": r["title"]}, ensure_ascii=False) + "\n")
        for jid in removed_ids:
            f.write(json.dumps({"event": "removed", "job_id": jid}, ensure_ascii=False) + "\n")
    open(os.path.join(out, "report.md"), "w", encoding="utf-8").write(
        report(rows, added, removed_ids, month, boards))
    open(os.path.join(out, "SCHEMA.md"), "w", encoding="utf-8").write(SCHEMA_MD)

    zpath = os.path.join(out, "techjobs_feed_%s.zip" % month)
    pack = ["jobs.csv", "jobs.jsonl", "changelog.jsonl", "report.md", "SCHEMA.md"]
    # 固定条目时间戳与外部属性：同样内容重跑产出字节完全一致，买方哈希校验才稳定
    stamp = (int(month[:4]), int(month[5:7]), 1, 0, 0, 0)
    with zipfile.ZipFile(zpath, "w", zipfile.ZIP_DEFLATED) as z:
        for name in pack:
            zi = zipfile.ZipInfo(name, date_time=stamp)
            zi.compress_type = zipfile.ZIP_DEFLATED
            zi.external_attr = 0o644 << 16
            z.writestr(zi, open(os.path.join(out, name), "rb").read())
    sha = hashlib.sha256(open(zpath, "rb").read()).hexdigest()
    manifest = {
        "product": "TechJobs Feed", "month": month, "schema_version": SCHEMA_VERSION,
        "rows": len(rows), "companies": len({r["company"] for r in rows}),
        "sources": len(boards), "added": len(added), "removed": len(removed_ids),
        "fetched_at": fetched, "generated_at": dt.datetime.now().isoformat(timespec="seconds"),
        "zip_bytes": os.path.getsize(zpath), "zip_sha256": sha, "files": pack + [os.path.basename(zpath)],
    }
    open(os.path.join(out, "manifest.json"), "w", encoding="utf-8").write(
        json.dumps(manifest, ensure_ascii=False, indent=2))
    snap = {"month": month, "rows": len(rows), "sha256": sha,
            "at": manifest["generated_at"]}
    st["last_month"] = month
    st["last_ids"] = sorted(cur)
    st["snapshots"] = ([s for s in st.get("snapshots", []) if s.get("month") != month] + [snap])[-24:]
    write_state(st)
    return manifest, out


def info():
    rows, fetched, boards = load_jobs()
    print("数据源:", CACHE)
    print("岗位:", len(rows), "公司:", len({r["company"] for r in rows}), "源:", len(boards))
    print("远程:", sum(1 for r in rows if r["remote"] == "true"),
          "带薪资:", sum(1 for r in rows if r["salary_min"]))
    print("抓取时间:", dt.datetime.fromtimestamp(fetched).isoformat() if fetched else "—")
    print("已出快照:", [(s["month"], s["rows"]) for s in read_state().get("snapshots", [])])


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("cmd", nargs="?", default="info", choices=["info", "snapshot"])
    ap.add_argument("--month")
    ap.add_argument("--sync", action="store_true")
    a = ap.parse_args()
    if a.cmd == "info":
        return info()
    m, out = build(a.month, a.sync)
    print("快照已生成:", out)
    print(json.dumps(m, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
