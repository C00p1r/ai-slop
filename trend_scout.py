#!/usr/bin/env python3
"""
抓取 A/B/C 三主題近期高流量 Shorts 的特徵與高讚留言，輸出 trends_snapshot.json。
僅使用 Python 標準函式庫，無需額外 pip install。

環境變數:
  YOUTUBE_API_KEY  必填，Google Cloud Console 啟用 YouTube Data API v3 的 API Key。

用法:
  YOUTUBE_API_KEY="xxx" python trend_scout.py
  YOUTUBE_API_KEY="xxx" python trend_scout.py --days 14 --max-per-query 10 --output trends_snapshot.json
"""

import argparse
import json
import os
import re
import sys
from collections import Counter
from datetime import datetime, timedelta, timezone
from urllib.error import HTTPError
from urllib.parse import urlencode
from urllib.request import urlopen

API_BASE = "https://www.googleapis.com/youtube/v3"

# 對應 strategy_rules.md 的 A/B/C 輪播主題（英文關鍵字鎖定歐美日韓流量）
DEFAULT_TOPICS = {
    "A": {"name": "微縮廚房", "queries": ["miniature cooking ASMR shorts", "tiny kitchen food ASMR"]},
    "B": {"name": "羊毛氈治癒", "queries": ["needle felting ASMR shorts", "wool felt craft satisfying"]},
    "C": {"name": "社畜寵物", "queries": ["office cat desk shorts", "cute pet working desk ASMR"]},
}


def api_get(endpoint: str, params: dict) -> dict:
    url = f"{API_BASE}/{endpoint}?{urlencode(params)}"
    with urlopen(url, timeout=20) as resp:
        return json.loads(resp.read().decode("utf-8"))


def parse_iso_duration(duration: str) -> int:
    """將 ISO 8601 時長 (如 PT15S, PT1M2S) 轉成秒數。"""
    m = re.fullmatch(r"PT(?:(\d+)H)?(?:(\d+)M)?(?:(\d+)S)?", duration or "")
    if not m:
        return 0
    hours, minutes, seconds = (int(x) if x else 0 for x in m.groups())
    return hours * 3600 + minutes * 60 + seconds


def extract_hashtags(text: str) -> list[str]:
    return [tag.lower() for tag in re.findall(r"#([A-Za-z0-9_]+)", text or "")]


def fetch_top_comments(api_key: str, video_id: str, max_results: int = 3) -> list[dict]:
    try:
        data = api_get(
            "commentThreads",
            {
                "part": "snippet",
                "videoId": video_id,
                "order": "relevance",
                "maxResults": max_results,
                "textFormat": "plainText",
                "key": api_key,
            },
        )
    except HTTPError as e:
        # 留言關閉 (403 commentsDisabled) 或配額不足時略過，不中斷整體流程
        if e.code in (403, 404):
            return []
        raise
    comments = []
    for item in data.get("items", []):
        top = item.get("snippet", {}).get("topLevelComment", {}).get("snippet", {})
        comments.append(
            {
                "text": (top.get("textDisplay") or "").strip()[:200],
                "likes": int(top.get("likeCount", 0)),
            }
        )
    comments.sort(key=lambda c: c["likes"], reverse=True)
    return comments


def search_topic_shorts(
    api_key: str,
    queries: list[str],
    published_after_iso: str,
    max_per_query: int,
    max_duration_sec: int,
    fetch_comments_top_n: int,
) -> dict:
    video_ids: list[str] = []
    seen: set[str] = set()
    for q in queries:
        data = api_get(
            "search",
            {
                "part": "id",
                "q": q,
                "type": "video",
                "videoDuration": "short",
                "order": "viewCount",
                "publishedAfter": published_after_iso,
                "maxResults": max_per_query,
                "key": api_key,
            },
        )
        for item in data.get("items", []):
            vid = item.get("id", {}).get("videoId")
            if vid and vid not in seen:
                seen.add(vid)
                video_ids.append(vid)

    if not video_ids:
        return {"sample_count": 0, "top_hashtags": [], "publish_hours_utc": [], "videos": []}

    details = api_get(
        "videos",
        {
            "part": "snippet,contentDetails,statistics",
            "id": ",".join(video_ids[:50]),
            "key": api_key,
        },
    )

    videos = []
    hashtag_counter: Counter[str] = Counter()
    hour_counter: Counter[int] = Counter()

    for item in details.get("items", []):
        duration_sec = parse_iso_duration(item.get("contentDetails", {}).get("duration", ""))
        if duration_sec == 0 or duration_sec > max_duration_sec:
            continue

        snippet = item.get("snippet", {})
        stats = item.get("statistics", {})
        views = int(stats.get("viewCount", 0))
        likes = int(stats.get("likeCount", 0))
        comments = int(stats.get("commentCount", 0))
        engagement_pct = round(((likes + comments) / views) * 100, 2) if views > 0 else 0.0

        title = snippet.get("title", "")
        desc = snippet.get("description", "")
        tags = [t.lower() for t in snippet.get("tags", [])]
        hashtags = list(dict.fromkeys(extract_hashtags(title) + extract_hashtags(desc)))
        for h in hashtags:
            hashtag_counter[h] += 1

        pub_str = snippet.get("publishedAt", "")
        if pub_str:
            pub_dt = datetime.fromisoformat(pub_str.replace("Z", "+00:00"))
            hour_counter[pub_dt.hour] += 1

        videos.append(
            {
                "video_id": item["id"],
                "title": title,
                "channel": snippet.get("channelTitle", ""),
                "published_at": pub_str,
                "duration_sec": duration_sec,
                "views": views,
                "likes": likes,
                "comments": comments,
                "engagement_pct": engagement_pct,
                "hashtags": hashtags[:10],
                "tags": tags[:10],
                "top_comments": [],
            }
        )

    videos.sort(key=lambda v: v["views"], reverse=True)
    for v in videos[:fetch_comments_top_n]:
        v["top_comments"] = fetch_top_comments(api_key, v["video_id"], max_results=3)

    return {
        "sample_count": len(videos),
        "top_hashtags": [{"tag": t, "count": c} for t, c in hashtag_counter.most_common(12)],
        "publish_hours_utc": [{"hour": h, "count": c} for h, c in hour_counter.most_common(5)],
        "videos": videos[:10],
    }


def main() -> None:
    parser = argparse.ArgumentParser(description="Analyze trending YouTube Shorts for ai-slop.")
    parser.add_argument("--days", type=int, default=14, help="搜尋近幾天的影片 (預設 14)")
    parser.add_argument("--max-per-query", type=int, default=10, help="每組關鍵字抓取上限 (預設 10)")
    parser.add_argument("--max-duration", type=int, default=60, help="Shorts 最長秒數 (預設 60)")
    parser.add_argument("--comments-top-n", type=int, default=5, help="抓前幾支熱門影片的高讚留言 (預設 5)")
    parser.add_argument("--output", default="trends_snapshot.json", help="輸出 JSON 路徑")
    args = parser.parse_args()

    api_key = os.environ.get("YOUTUBE_API_KEY", "").strip()
    if not api_key:
        print("錯誤: 未設定環境變數 YOUTUBE_API_KEY", file=sys.stderr)
        sys.exit(1)

    now_utc = datetime.now(timezone.utc)
    published_after_iso = (now_utc - timedelta(days=args.days)).strftime("%Y-%m-%dT%H:%M:%SZ")

    snapshot = {
        "generated_at_utc": now_utc.strftime("%Y-%m-%dT%H:%M:%SZ"),
        "window_days": args.days,
        "max_duration_sec": args.max_duration,
        "topics": {},
    }

    for code, info in DEFAULT_TOPICS.items():
        result = search_topic_shorts(
            api_key=api_key,
            queries=info["queries"],
            published_after_iso=published_after_iso,
            max_per_query=args.max_per_query,
            max_duration_sec=args.max_duration,
            fetch_comments_top_n=args.comments_top_n,
        )
        snapshot["topics"][code] = {
            "name": info["name"],
            "queries": info["queries"],
            **result,
        }
        print(f"[{code}] {info['name']}: 收集 {result['sample_count']} 支有效 Shorts")

    with open(args.output, "w", encoding="utf-8") as f:
        json.dump(snapshot, f, ensure_ascii=False, indent=2)
    print(f"完成: {args.output}")


if __name__ == "__main__":
    main()
