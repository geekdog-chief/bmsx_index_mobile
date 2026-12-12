"""研究模块数据读取层：只读，绝不修改任何原始数据（规范 2.1/5.1）。"""
import csv
import json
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

# C8：细分板块缺映射定义，暂以宽板块近似（diagnostics 标注 approximation）
SECTOR_ETF_MAP = {
    "科技与数字经济":   {"etfs": ["chip", "comm"], "research_sectors": ["芯片", "通信"]},
    "消费":            {"etfs": ["wine"],          "research_sectors": ["酒"]},
    "金融地产基建":     {"etfs": ["broker", "estate", "bank", "infra"],
                        "research_sectors": ["证券保险", "房地产", "银行", "基建"]},
    "资源化工与公用":   {"etfs": ["power"],         "research_sectors": ["电力"]},
}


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
    """llm_scores_ollama.json → {post_id: entry}。fear/greed 是评分唯一事实来源。"""
    p = Path(path)
    if not p.exists():
        raise FileNotFoundError(str(p))
    data = json.loads(p.read_text(encoding="utf-8"))
    out = {}
    for k, v in (data.get("entries") or data).items():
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
                    rows.append((r["日期"], float(r["开盘"]), float(r["收盘"])))
                except (KeyError, ValueError):
                    continue
        rows.sort(key=lambda x: x[0])
        out[key] = rows
    return out
