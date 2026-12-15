"""Validate your API key, get a token and save real responses to data/probe/ (git-ignored).

Usage:  .venv/bin/python scripts/probe.py
Prints only the STRUCTURE (field names and types), never your values.
"""

import asyncio
import json
import sys
import time
from datetime import date, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from garmin_mcp.config import DEFAULT_STATE_DIR, load_garmin_api_key  # noqa: E402
from garmin_mcp.garmin import GarminClient, GarminError  # noqa: E402

OUT = ROOT / "data" / "probe"


def shape(v, depth=0, max_depth=3):
    if isinstance(v, dict):
        if depth >= max_depth:
            return "{...}"
        return {k: shape(x, depth + 1, max_depth) for k, x in v.items()}
    if isinstance(v, list):
        return [shape(v[0], depth + 1, max_depth), f"... ({len(v)} items)"] if v else []
    return type(v).__name__


async def main():
    OUT.mkdir(parents=True, exist_ok=True, mode=0o700)
    c = GarminClient(load_garmin_api_key(), cache_file=DEFAULT_STATE_DIR / "token.json")
    try:
        await c.tokens.get()
        print(f"✓ Token OK, expires in {(c.tokens.expires_at - time.time()) / 3600:.1f} h\n")
        today = date.today()
        week = (today - timedelta(days=6)).isoformat()
        calls = {
            "activities": c.search_activities(limit=5, start_date=(today - timedelta(days=30)).isoformat(),
                                              end_date=today.isoformat()),
            "hr_zones": c.get_heart_rate_zones(),
            "sleep": c.get_sleep_summaries(week, today.isoformat()),
            "hrv": c.get_hrv_summaries(week, today.isoformat()),
            "daily": c.get_daily_summaries(week, today.isoformat()),
        }
        results = {}
        for name, coro in calls.items():
            try:
                results[name] = await coro
                (OUT / f"{name}.json").write_text(json.dumps(results[name], indent=2, ensure_ascii=False))
                print(f"✓ {name}")
            except GarminError as e:
                print(f"✗ {name}: {e}")
        acts = results.get("activities")
        acts = acts if isinstance(acts, list) else (acts or {}).get("activityList", [])
        if acts:
            aid = acts[0].get("activityId")
            for name, coro in {"activity_detail": c.get_activity(aid), "activity_workouts": c.get_activity_workouts(aid)}.items():
                try:
                    results[name] = await coro
                    (OUT / f"{name}.json").write_text(json.dumps(results[name], indent=2, ensure_ascii=False))
                    print(f"✓ {name}")
                except GarminError as e:
                    print(f"✗ {name}: {e}")
            try:
                blob = await c.download_activity(aid)
                (OUT / "activity.zip").write_bytes(blob)
                print(f"✓ activity file ({len(blob)} bytes)")
            except GarminError as e:
                print(f"✗ activity file: {e}")
        else:
            print("(no activities in the last 30 days)")
        print("\n=== Structure (no values) ===")
        print(json.dumps({k: shape(v) for k, v in results.items()}, indent=1)[:15000])
        print(f"\nFull responses saved to {OUT} (git-ignored).")
    finally:
        await c.aclose()


asyncio.run(main())
