# Cloud One · 一页云部署说明

把 **Careers Radar 招聘 API** 和 **TechJobs Feed 月度数据集** 两个收费服务合成一个单进程，部署到 Render 免费层即可 7×24 自动收钱发货，不依赖老板电脑常开。

## 本地实测
`python test_cloud.py` → 9/9 通过（统一健康 / 招聘 API 搜索 / 发货健康 / 假签名 403 / 付款回调自动发码 / 真实取回 137 KB zip / 旧路径别名 / 环境变量付费 Key）。

## 部署步骤（Render 免费层，约 5 分钟）
1. 把整个 `E:/0独立站/tools/新路子项目/` 推到 GitHub 仓库（含 `careers_radar/`、`jobs_dataset/`、`cloud_deploy/` 三个目录和它们各自的 `data/`、`dist/`）。
2. 打开 https://render.com → New → Web Service → 连这个仓库。
3. 填：
   - Build Command：留空（纯 Python 标准库，无需安装依赖）
   - Start Command：`python cloud_deploy/cloud_server.py`
   - Plan：Free
4. 加 3 个环境变量（值从 Lemon Squeezy 后台拿，按 `老板物理端_一页清单.md` B 节）：
   - `LEMONSQUEEZY_SECRET` = Lemon Squeezy Webhook Secret
   - `PUBLIC_BASE` = Render 给你的域名，如 `https://local-ai-cloud-one.onrender.com`
   - `CLOUD_API_KEYS` = JSON 字符串，如 `{"cr_客户key": {"quota": 10000, "used": 0, "day": "2026-12-27", "active": true}}`（可选，付费 Key 重启不失效用）
5. 在 Lemon Squeezy 后台把 Webhook URL 指向：
   - 招聘 API Pro：`https://<你的域名>/v1/webhooks/lemonsqueezy`
   - TechJobs Feed：`https://<你的域名>/webhook`
   - 两个都带 `X-Signature`，用同一个 Secret。
6. 客户拿到的下载链接会自动拼成 `https://<你的域名>/get?token=...`，72 小时有效。

## 路由表
| 路径 | 用途 |
|---|---|
| `/health` | 统一健康 |
| `/api/v1/health`、`/api/v1/jobs`、`/api/v1/pricing` | Careers Radar 招聘 API（免费 100 次/天 + 付费 Key） |
| `/v1/...` | 同上别名，兼容原文档 |
| `/feed/health`、`/feed/get?token=...`、`/feed/webhook` | TechJobs Feed 发货与回调 |
| `/get?token=...`、`/webhook` | 同上别名，兼容原文档 |

## 重启不失效
- `LEMONSQUEEZY_SECRET` 固定签名密钥，重启后旧下载链接仍可验签。
- `PUBLIC_BASE` 固定下载域名，重启后发给客户的链接不会变。
- `CLOUD_API_KEYS` 启动时写回 `keys.json`，付费客户 Key 不丢。
- 免费层磁盘是临时的：`orders.jsonl` / `usage.json` 重启会重置，但不影响已发出去的签名下载链接和固定 Key；要长期留存订单台账，升 Render 付费层挂一块盘即可（约 $7/月）。

## 证伪线
按台账 M-004 / M-009：6 周 0 付费调用 / 2 周无人愿付定金 → 停掉该服务。
