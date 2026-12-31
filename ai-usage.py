#!/usr/bin/env python3
"""Daily Claude usage of Elemente Clipper, from data/ai_usage.jsonl (written by the local patch in clipper/ai.py).
"API equiv $" is what the same tokens would cost on the Anthropic API; on a Claude Code plan they count
against your plan's usage limits instead of being billed."""
import json
import sys
from collections import defaultdict
from pathlib import Path

log = Path(__file__).resolve().parent / "data" / "ai_usage.jsonl"
if not log.exists():
    sys.exit("No usage logged yet (data/ai_usage.jsonl is created on the first Claude call).")
days = defaultdict(lambda: defaultdict(float))
for line in log.read_text(encoding="utf-8").splitlines():
    try:
        r = json.loads(line)
    except ValueError:
        continue
    d = days[r["ts"][:10]]
    d["calls"] += 1
    d["errors"] += r.get("error", False)
    for k in ("input", "cache_write", "cache_read", "output", "cost_usd"):
        d[k] += r.get(k, 0)
print(f"{'day':<11} {'calls':>5} {'input':>9} {'cache wr':>9} {'cache rd':>10} {'output':>8} {'total tok':>10} {'API equiv $':>11}")
for day in sorted(days):
    d = days[day]
    total = d["input"] + d["cache_write"] + d["cache_read"] + d["output"]
    print(f"{day:<11} {int(d['calls']):>5} {int(d['input']):>9,} {int(d['cache_write']):>9,} {int(d['cache_read']):>10,} "
          f"{int(d['output']):>8,} {int(total):>10,} {d['cost_usd']:>11.2f}")
