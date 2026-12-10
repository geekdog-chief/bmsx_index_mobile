# KNOWN_ISSUES.md —— 已知问题台账（验收者按此核对，修复后打勾并注明日期）

| # | 问题 | 严重 | 状态 |
|---|---|---|---|
| K1 | collectors 质量字段（rawRows/coverageDays/capHit/coverageStatus）记了但 cache_is_usable 零消费——部分采集/反爬截断被当完整数据 | 高 | 已关闭 2026-11-27（quality_gate.py 观测层落地，ChatGPT 架构审查批准稿实施；判定序 empty→hot_feed→partial→unknown→full，状态映射逐字核对 collectors.py；不踢出只打标，公式零改动。107/107 测试通过；推送后线上 data.js 确认 diagnostics.dataQuality 存在：full 149/partial 117/hot_feed 35/unknown 0/empty 9，合计=310 ✓） |
| K2 | 板块热度重复计权：原作者 heat 内嵌约 18% 老情绪 + 注入 20% 羊驼 ≈ 36% 总情绪；activityHeat 字段名不副实 | 中 | 已披露，接受现状（排名逻辑自洽） |
| K3 | 跨平台内容重复：帖子 id 带平台前缀，同帖多平台转发拿不同 id，id 去重抓不到 | 低 | 开放（只披露不处理，防误删研究价值数据） |
| K4 | 12B 模型服从性上限：漏 id 级联重试是设计内行为，长帖/特殊字符偶发 JSON 残缺 | 低 | 接受（校验层兜底，数据不会错只会慢） |
| K5 | 基建 ETF（516950）规模 1 亿、日均成交 600 万，流动性薄 | 低 | 黄牌挂账（研究用日线无妨，真买另说） |
| K6 | Windows 16 线程并发写测试 2 例固有失败（杀软/文件锁，原作者测试，非运行链） | 低 | 不修（用户裁定"能跑就行"） |
| K7 | 东财接口改版会断 akshare，增量停更 | 中 | 缓解中：_last_run.txt 心跳+防限流版（6s/重试）；已有 CSV 永不丢 |
| K8 | 补跑撞 15:40 定时任务 | 中 | 已缓解：双进程锁（2026-11-25 二轮整改）+ 21:30 前开跑纪律 |
| K9 | .corrupt.csv 备份与研究日志同目录，长期或堆积 | 低 | 已给策略：每月手动删一次（2026-11-25 定），未自动化 |
| K10 | 情绪口径断代：2026-11-25 前无 fear/greed 历史（状态变量不可回溯） | — | 已入宪（RESEARCH_PLAN §2.1，研究只用之后数据） |
| K11 | 文档漂移：PROJECT_ARCHITECTURE 记 sw v18/测试 66 用例，MODULE_MAP 残留 A7 编号与 sync_all 留档行，单文件交接状态段停在 11-25 | 低 | 开放（P2 文档项，下次出包覆盖，不阻塞运行） |
| K12 | ~~cleanup 窗口推送的根 .cmd 为 UTF-8+LF~~ **误报撤销**（2026-11-27）：仓库 cmd 自始至终为 GBK；根因是验证侧抓包工具将 GBK 字节静默转码为 UTF-8，污染了编码判断。附带产物 fix_cmd_encoding.ps1 / 一键统一cmd编码.cmd 已无存在必要，随本次提交删除 | 低 | 已关闭（误报） |
| K13 | Ollama JSON Schema 对照（2026-12-10，Gemma 4:12b，同一固定 seed/80 条）：无 schema 噪声底方向符号 64/80（80.0%）、persona 70/80（87.5%），均值 -0.200、标准差 1.2083；67 次响应、缺 id 177/304（58.22%）、875.8s。Schema 组方向符号 64/80（80.0%）、persona 70/80（87.5%），均值 -0.175、标准差 1.1808；12 次响应、缺 id 0/80（0%）、336.8s。相对噪声底分布偏移：均值 +0.025、标准差 -0.0275；一致率差均为 0，落入 75%–85% 噪声带；相较对照快 2.60x。150s 预期未达（实测为 2.25x），留待生产验收复核。结论：分布中性、schema 格式/速度收益成立，默认开启；报告见 data/model_validation_gemma4_12b_no_schema.json、data/model_validation_gemma4_12b_schema_repeat.json、data/model_validation_gemma4_12b_noise_floor.json。字段消费备注：LLM 的 sarcasm/newcomer 目前不被 update_index_llm 聚合消费（newcomer 另有词典/原生指标路径）。Qwen2.5:7b 80 条证伪归档：direction 符号 53.75%、persona 86.25%，未达到换模门槛，模型保持 Gemma | 中 | Schema 已开启；生产 .cmd 验收待用户审 diff 后进行 |
| K14 | Windows unittest 基线：tests/test_concurrency_write.py 两项同路径并发写分别出现 PermissionError（Windows 文件锁/杀软瞬时拒绝）；本轮按用户要求不修。全量运行另在 update_index_llm 锁接管测试的死 PID 文件 unlink 处被 KeyboardInterrupt 中断，需与上述两项分开看待 | 低 | 已记录；不在本轮修 |

## 已修复待推送（在交付包中，用户覆盖推送后生效）
二轮整改a+b（原子锁/评分锁/未来日期/成功率推断/CSV保护/发布暂存/覆盖字段等 12 项）/ P0-1 退出码链（cmd 阻断+UpdateSkipped+exit 2 契约）/ E2E 全链路测试 69 例 / 前端清理：立即更新按钮+进度条+死 CSS 删除（2026-11-27，sw v23）/ K12 撤销（编码误报，验证工具转码污染）

## 已修复留档（2026-11-25 整改史）
标题主键错配 P1-4 / GUI 白算不落盘 P1-1/P1-3 / NOW 冻结 P1-2 / num_ctx 4096 默认坑 / 200字截断 / 输出无校验 / 恐惧档位反向 / 徽章穿模 / SW 缓存不更新 / 无名次板块顶榜首 / Number(null)×2 / CSV 坏格式 / 窗口 now() 基准 / 四文件混合发布 / 锁覆盖不全+非原子 / CSV 损坏清空历史 / 未来日期污染 / 成功率 mtime 推断 / 全量重下价格
