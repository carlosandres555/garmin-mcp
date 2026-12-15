from garmin_mcp.shape import compact, summarize_activity


def test_compact():
    assert compact({"a": None, "b": {"c": []}, "d": [1, None], "e": 0}) == {"d": [1], "e": 0}


def test_summary_pace():
    s = summarize_activity({"activityId": 1, "activityType": {"typeKey": "running"}, "averageSpeed": 1000 / 330})
    assert s["avg_pace_min_km"] == "5:30" and s["type"] == "running"


def test_summary_fallback_raw():
    assert summarize_activity({"foo": 1}) == {"foo": 1}
