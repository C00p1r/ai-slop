#!/usr/bin/env python3
"""
用 ffmpeg 自動偵測爆款參考影片的鏡頭切換點 (scene detection)，
輸出:
  1. 每鏡代表關鍵影格 (shot_01.jpg, shot_02.jpg, ...)
  2. 總覽縮圖牆 (contact_sheet.jpg) — 方便整張丟給 AI 一次分析節奏與構圖
  3. 鏡頭時間軸藍圖 (blueprint.json) — 記錄每鏡 start/end/duration 秒數

僅使用 Python 標準函式庫 + 系統 ffmpeg/ffprobe，免 pip install。

用法:
  python extract_refs.py refs\viral.mp4
  python extract_refs.py refs\viral.mp4 --out-dir refs\tamo_cake --threshold 0.30 --max-shots 18
"""

import argparse
import json
import math
import os
import re
import subprocess
import sys


def get_duration(video_path: str) -> float:
    cmd = [
        "ffprobe", "-v", "error",
        "-show_entries", "format=duration",
        "-of", "default=noprint_wrappers=1:nokey=1",
        video_path,
    ]
    res = subprocess.run(cmd, capture_output=True, text=True, check=True)
    return float(res.stdout.strip())


def detect_cuts(video_path: str, threshold: float, min_gap: float) -> list[float]:
    """用 ffmpeg select='gt(scene,THRESHOLD)' 抓取換鏡時間點 (秒)。"""
    cmd = [
        "ffmpeg", "-hide_banner", "-i", video_path,
        "-filter:v", f"select='gt(scene,{threshold})',showinfo",
        "-f", "null", "-",
    ]
    res = subprocess.run(cmd, capture_output=True, text=True, check=False)
    pts_times = [float(m) for m in re.findall(r"pts_time:([0-9]+(?:\.[0-9]+)?)", res.stderr)]

    cuts = [0.0]
    for t in pts_times:
        if t - cuts[-1] >= min_gap:
            cuts.append(t)
    return cuts


def extract_frame(video_path: str, timestamp: float, out_path: str) -> None:
    cmd = [
        "ffmpeg", "-y", "-hide_banner", "-loglevel", "error",
        "-ss", f"{timestamp:.3f}",
        "-i", video_path,
        "-frames:v", "1",
        "-q:v", "3",
        out_path,
    ]
    subprocess.run(cmd, check=True)


def build_contact_sheet(frame_paths: list[str], out_path: str, cols: int = 4) -> None:
    """用 ffmpeg tile 將所有關鍵影格拼成一張總覽圖。"""
    n = len(frame_paths)
    if n == 0:
        return
    rows = math.ceil(n / cols)
    # 寫入臨時 concat 清單，依序輸出成一張 4xN 縮圖牆
    tmp_dir = os.path.dirname(out_path)
    list_path = os.path.join(tmp_dir, "_frames_list.txt")
    with open(list_path, "w", encoding="utf-8") as f:
        for p in frame_paths:
            safe_p = os.path.abspath(p).replace("\\", "/").replace("'", "'\\''")
            f.write(f"file '{safe_p}'\n")
            f.write("duration 1\n")
        # concat demuxer 最後一筆補一行避免漏張
        last_p = os.path.abspath(frame_paths[-1]).replace("\\", "/").replace("'", "'\\''")
        f.write(f"file '{last_p}'\n")

    try:
        cmd = [
            "ffmpeg", "-y", "-hide_banner", "-loglevel", "error",
            "-f", "concat", "-safe", "0", "-i", list_path,
            "-vf", f"scale=360:-1,tile={cols}x{rows}:padding=6:color=black",
            "-frames:v", "1",
            "-q:v", "3",
            out_path,
        ]
        subprocess.run(cmd, check=True)
    finally:
        if os.path.exists(list_path):
            os.remove(list_path)


def main() -> None:
    parser = argparse.ArgumentParser(description="Extract reference shot keyframes and timing blueprint via ffmpeg.")
    parser.add_argument("video", help="參考影片路徑 (例如 refs/viral.mp4)")
    parser.add_argument("--out-dir", help="輸出資料夾 (預設 refs/<檔名>)")
    parser.add_argument("--threshold", type=float, default=0.22, help="換鏡靈敏度 0~1，越小切越多 (預設 0.22)")
    parser.add_argument("--min-gap", type=float, default=1.0, help="相鄰鏡頭最短間隔秒數 (預設 1.0)")
    parser.add_argument("--max-shots", type=int, default=16, help="最多保留幾鏡 (預設 16)")
    args = parser.parse_args()

    if not os.path.exists(args.video):
        print(f"錯誤: 找不到檔案 {args.video}", file=sys.stderr)
        sys.exit(1)

    stem = os.path.splitext(os.path.basename(args.video))[0]
    out_dir = args.out_dir or os.path.join("refs", stem)
    os.makedirs(out_dir, exist_ok=True)

    total_dur = get_duration(args.video)
    cuts = detect_cuts(args.video, args.threshold, args.min_gap)

    # 組成每一鏡的 (start, end)
    segments = []
    for i, start in enumerate(cuts):
        end = cuts[i + 1] if i + 1 < len(cuts) else total_dur
        if end - start >= 0.4:
            segments.append((start, end))
    segments = segments[: args.max_shots]

    shots = []
    frame_paths = []
    for idx, (start, end) in enumerate(segments, start=1):
        # 取該鏡 35% 處當代表影格，避開轉場模糊
        sample_t = start + (end - start) * 0.35
        fname = f"shot_{idx:02d}.jpg"
        fpath = os.path.join(out_dir, fname)
        extract_frame(args.video, sample_t, fpath)
        frame_paths.append(fpath)
        shots.append(
            {
                "index": idx,
                "start_sec": round(start, 2),
                "end_sec": round(end, 2),
                "duration_sec": round(end - start, 2),
                "sample_sec": round(sample_t, 2),
                "keyframe": fname,
            }
        )

    sheet_path = os.path.join(out_dir, "contact_sheet.jpg")
    build_contact_sheet(frame_paths, sheet_path, cols=4)

    blueprint = {
        "source_video": os.path.basename(args.video),
        "total_duration_sec": round(total_dur, 2),
        "threshold": args.threshold,
        "shot_count": len(shots),
        "avg_shot_sec": round(sum(s["duration_sec"] for s in shots) / len(shots), 2) if shots else 0.0,
        "shots": shots,
    }
    bp_path = os.path.join(out_dir, "blueprint.json")
    with open(bp_path, "w", encoding="utf-8") as f:
        json.dump(blueprint, f, ensure_ascii=False, indent=2)
        f.write("\n")

    print(f"完成拆解: 共 {len(shots)} 鏡 (平均每鏡 {blueprint['avg_shot_sec']}s)")
    print(f"- 關鍵影格: {os.path.join(out_dir, 'shot_01.jpg')} ~ shot_{len(shots):02d}.jpg")
    print(f"- 總覽縮圖牆: {sheet_path}")
    print(f"- 時間軸藍圖: {bp_path}")


if __name__ == "__main__":
    main()
