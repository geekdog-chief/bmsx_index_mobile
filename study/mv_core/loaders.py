"""研究模块数据读取层：只读，绝不修改任何原始数据（规范 2.1/5.1）。"""
import csv
import json
import math
from pathlib import Path

PLATFORMS = ("ths", "eastmoney", "sina", "taoguba")  # 固定四平台（25% 权重）

ETF_MAP = {
    "hs300":    {"code": "510300", "name": "沪深300",   "file": "hs300_510300.csv",  "group": "benchmark"},
    "chip":     {"code": "159995", "name": "芯片",      "file": "chip_159995.csv",   "group": "core"},
    "comm":     {"code": "515880", "name": "通信",      "file": "comm_515880.csv",   "group": "core"},
    "wine":     {"code": "512690", "name": "酒",        "file": "wine_512690.csv",   "group": "core"},
    "broker":   {"code": "512070", "name": "证券保险",  "file": "broker_512070.csv", "group": "core"},
    "estate":   {"code": "512200", "name": "房地产",    "file": "realestate_512200.csv", "group": "cold"},
    "bank":     {"code": "512800", "name": "银行",      "file": "bank_512800.csv",   "group": "cold"},
    "infra":    {"code": "516950", "name": "基建",      "file": "infra_516950.csv",  "group": "cold"},
    "power":    {"code": "159611", "name": "电力",      "file": "power_159611.csv",  "group": "cold"},
    "drug":     {"code": "159992", "name": "创新药",    "file": "innovdrug_159992.csv", "group": "redundant"},
    "medical":  {"code": "159883", "name": "医疗器械",  "file": "meddevice_159883.csv","group": "redundant"},
    "gold":     {"code": "159562", "name": "黄金股",    "file": "goldstock_159562.csv", "group": "redundant"},
    "robot":    {"code": "159770", "name": "机器人",    "file": "robot_159770.csv",  "group": "redundant"},
}

# 八大正式研究板块 → SECTORS 细分板块名（逐一核对 sector_catalog.py，C8 已解决）
RESEARCH_SECTORS = {
    "芯片":   {"catalog_sectors": ["芯片设计", "半导体设备材料"], "etfs": ["chip"]},
    "通信":   {"catalog_sectors": ["通信设备与运营"],              "etfs": ["comm"]},
    "酒":     {"catalog_sectors": ["白酒"],                        "etfs": ["wine"]},
    "证券保险": {"catalog_sectors": ["券商保险"],                    "etfs": ["broker"]},
    "房地产": {"catalog_sectors": ["房地产开发"],                  "etfs": ["estate"]},
    "银行":   {"catalog_sectors": ["银行"],                        "etfs": ["bank"]},
    "基建":   {"catalog_sectors": ["基建央企"],                    "etfs": ["infra"]},
    "电力":   {"catalog_sectors": ["电力运营", "电网设备"],         "etfs": ["power"]},
}
FORMAL_SECTOR_NAMES = tuple(RESEARCH_SECTORS.keys())


def load_catalog_code_map():
    """sector_catalog.SECTORS → {个股代码: 细分板块名}（冻结模块，只读）。"""
    from sector_catalog import SECTORS
    m = {}
    for _key, sec in SECTORS.items():
        for code, _name in sec["sourceStocks"]:
            m[str(code)] = str(sec["name"])
    return m


def load_cache(path):
    """forum_cache.json → {source_key: source_dict}，缺失时抛 FileNotFoundError。"""
    p = Path(path)
    if not p.exists():
        raise FileNotFoundError(str(p))
    data = json.loads(p.read_text(encoding="utf-8"))
    return {k: v for k, v in data.items() if isinstance(v, dict)}


def iter_posts(cache):
    """产出 (source_key, platform, post) 三元组；platform 从 key 前缀推断。"""
    for key, src in cache.items():
        plat = str(src.get("platform") or "").lower()
        if not plat:
            for p in PLATFORMS:
                if str(key).startswith(p):
                    plat = p
                    break
        for post in (src.get("posts") or []):
            if isinstance(post, dict):
                yield key, plat, post


def load_store(path):
    """llm_scores_ollama.json → {post_id: entry}。fear/greed 是评分唯一事实来源。

    真实生产格式是 JSON 数组（llm_overlay._atomic_save_store:
    json.dumps(list(results.values()))），每项含 id。绝不修改原评分库结构。
    """
    p = Path(path)
    if not p.exists():
        raise FileNotFoundError(str(p))
    data = json.loads(p.read_text(encoding="utf-8"))
    out = {}
    if isinstance(data, list):                      # 生产真实格式
        for e in data:
            if isinstance(e, dict) and e.get("id") is not None:
                out[str(e["id"])] = e
    elif isinstance(data, dict):                    # 兼容旧 dict（仅测试遗留）
        for k, v in data.items():
            if isinstance(v, dict):
                out[str(k)] = v
    return out


def load_prices(price_dir):
    """{etf_key: [(date, open, close), ...]} 按日期升序；文件缺失则该标的不在结果里。"""
    out = {}
    d = Path(price_dir)
    for key, meta in ETF_MAP.items():
        f = d / meta["file"]
        if not f.exists():
            continue
        rows = []
        with f.open(encoding="utf-8-sig", newline="") as fh:
            for r in csv.DictReader(fh):
                try:
                    o, c = float(r["开盘"]), float(r["收盘"])
                except (KeyError, ValueError):
                    continue
                if not (math.isfinite(o) and math.isfinite(c)):  # NaN/Infinity 过滤
                    continue
                rows.append((r["日期"], o, c))
        rows.sort(key=lambda x: x[0])
        out[key] = rows
    return out
