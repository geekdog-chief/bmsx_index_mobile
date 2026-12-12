"""market_validation.js 生成与原子写入（规范 7.1/7.2/7.3）：tmp→JSON 校验→替换。
生成失败绝不覆盖旧有效文件；任何异常向上抛，由编排器兜底（规范 9）。"""
import json
import os
import tempfile
from pathlib import Path

SCHEMA_VERSION = 1
RESEARCH_VERSION = "v1.0"


def build_payload(*, generated_at, market_date, coverage, emotion_series,
                  market_series, forward_returns, events, statistics,
                  sectors, diagnostics):
    return {
        "schemaVersion": SCHEMA_VERSION,
        "generatedAt": generated_at,
        "marketDate": market_date,
        "researchVersion": RESEARCH_VERSION,
        "coverage": coverage,
        "emotionSeries": emotion_series,
        "marketSeries": market_series,
        "forwardReturns": forward_returns,
        "events": events,
        "statistics": statistics,
        "sectors": sectors,
        "diagnostics": diagnostics,
    }


def atomic_write(payload, target_path):
    """先写临时文件、JSON 自校验、再 os.replace 原子替换。"""
    target = Path(target_path)
    fd, tmp = tempfile.mkstemp(dir=str(target.parent), prefix=".mv_", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(payload, fh, ensure_ascii=False, separators=(",", ":"))
        with open(tmp, encoding="utf-8") as fh:   # 自校验
            json.load(fh)
        os.replace(tmp, str(target))
    except Exception:
        try: os.unlink(tmp)
        except OSError: pass
        raise
