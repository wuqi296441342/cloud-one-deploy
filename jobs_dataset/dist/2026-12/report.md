# TechJobs Feed · 2026-12 月度样例报告

本报告随数据集附送，用于让买方快速判断数据是否对得上自己的需求。

## 本期规模

- 岗位总数：**1520**（按 job_id 去重）
- 覆盖公司：**16** 家；数据源：**4** 个公开 ATS
- 远程岗位：**366**（24.1%）
- 带结构化薪资区间：**118**（7.8%）
- 本期新增：**0**；本期下架：**0**

## 公司分布 Top 10

| 公司 | 岗位数 |
|---|---|
| Stripe | 721 |
| Datadog | 375 |
| Airbnb | 198 |
| Notion | 174 |
| Linear | 30 |
| Toptal | 11 |
| Coalition Technologies | 2 |
| Credit Wellness, LLC | 1 |
| Fluence International, Inc. | 1 |
| IAPWE | 1 |

## 部门热度 Top 10

| 部门 | 岗位数 |
|---|---|
| 未标注 | 1294 |
| Sales | 69 |
| People | 19 |
| Outcomes Architect | 19 |
| Engineering | 19 |
| GTM | 16 |
| Product | 13 |
| Marketing | 11 |
| Revenue Operations & Strategy | 10 |
| Early Career | 9 |

## 数据源

| 源 | 岗位数 |
|---|---|
| greenhouse | 1294 |
| ashby | 204 |
| remotive | 11 |
| lever | 11 |

## 本期新增（前 15 条）

| 公司 | 职位 | 地点 |
|---|---|---|

## 字段与口径

- `job_id`：源站岗位唯一 ID，跨月稳定，可做增量对齐。
- `salary_min/max`：仅在源站给出明确数字时填充，时薪与模糊文本只保留 `salary_raw`，不折算、不编数。
- `remote`：源站标记为准；`first_seen` 取源站发布日期，`last_seen` 取本次快照日期。
- 全部字段来自公开招聘页，无登录、无爬虫绕过、无个人信息。

快照月份：2026-12
