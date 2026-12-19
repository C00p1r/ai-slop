#!/usr/bin/env python3
"""
讀取 scripts/<ID>.json，透過 gflow-cli 依序執行:
  1. images 階段: 免費生圖 (gflow image t2i) → clips/<ID>/frame_1.(jpg|png|...)
  2. videos 階段: 通過 35 點預算熔斷檢查後，圖生影片 (gflow video i2v) → clips/<ID>/1.mp4 ...
     並將累計花費寫回 experiment_log.json 的 flow_credits_used

用法:
  # 先免費生首幀圖確認構圖 (0 點)
  python generate.py A1 --stage images

  # 確認圖片 OK 後，跑圖生影片 (會做預算熔斷檢查)
  python generate.py A1 --stage videos

  # 乾跑只印指令，不執行也不花點數
  python generate.py A1 --stage all --dry-run

  # 若某段影片要重抽，只重跑第 2 鏡
  python generate.py A1 --stage videos --shots 2
"""

import argparse
import json
import os
import shutil
import subprocess
import sys

IMAGE_EXTS = (".jpg", ".jpeg", ".png", ".webp")


def load_json(path: str):
    with open(path, "r", encoding="utf-8") as f:
        return json.load(f)


def save_json(path: str, data) -> None:
    with open(path, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)
        f.write("\n")


def find_log_entry(log_data: list[dict], clip_id: str) -> dict | None:
    for item in log_data:
        if item.get("id") == clip_id:
            return item
    return None


def find_frame_file(out_dir: str, idx: int) -> str | None:
    for ext in IMAGE_EXTS:
        candidate = os.path.join(out_dir, f"frame_{idx}{ext}")
        if os.path.exists(candidate):
            return candidate
    return None


def resolve_gflow_bin() -> str:
    found = shutil.which("gflow")
    if found:
        return found
    # Windows 常見 Python312 Scripts 預設路徑保底
    fallback = r"C:\Python312\Scripts\gflow.exe"
    if os.path.exists(fallback):
        return fallback
    return "gflow"


def run_cmd(cmd: list[str], dry_run: bool) -> None:
    print("執行:", subprocess.list2cmdline(cmd))
    if dry_run:
        return
    subprocess.run(cmd, check=True)


def main() -> None:
    parser = argparse.ArgumentParser(description="Generate shorts assets via gflow-cli with credit cap.")
    parser.add_argument("clip_id", help="實驗編號，例如 A1 (會讀 scripts/A1.json)")
    parser.add_argument(
        "--stage",
        choices=("images", "videos", "all"),
        default="images",
        help="執行階段: images=先免費生圖確認(預設), videos=圖生影片, all=兩階段連跑",
    )
    parser.add_argument("--shots", help="只跑指定鏡頭編號，逗號分隔，例如 1,3")
    parser.add_argument("--dry-run", action="store_true", help="只印出指令，不實際呼叫 gflow")
    parser.add_argument("--project", help="選填: 指定同一個 Flow project ID")
    parser.add_argument("--log-file", default="experiment_log.json")
    args = parser.parse_args()

    script_path = os.path.join("scripts", f"{args.clip_id}.json")
    if not os.path.exists(script_path):
        print(f"錯誤: 找不到 {script_path}", file=sys.stderr)
        sys.exit(1)

    spec = load_json(script_path)
    out_dir = os.path.join("clips", args.clip_id)
    os.makedirs(out_dir, exist_ok=True)

    aspect = spec.get("aspect", "9:16")
    image_model = spec.get("image_model", "nano2")
    video_model = spec.get("video_model", "veo-lite")
    cap = int(spec.get("budget_credits_cap", 35))
    est_per_shot = int(spec.get("estimated_credits_per_shot", 10))

    target_shots = spec.get("shots", [])
    if args.shots:
        selected = {int(x.strip()) for x in args.shots.split(",") if x.strip()}
        target_shots = [s for s in target_shots if int(s["index"]) in selected]
    if not target_shots:
        print("錯誤: 沒有符合條件的鏡頭可執行", file=sys.stderr)
        sys.exit(1)

    gflow_bin = resolve_gflow_bin()
    if not args.dry_run and not shutil.which(gflow_bin) and not os.path.exists(gflow_bin):
        print("錯誤: 找不到 gflow 指令，請確認已安裝 gflow-cli。", file=sys.stderr)
        sys.exit(1)

    # 階段 1: 免費生圖
    if args.stage in ("images", "all"):
        for shot in target_shots:
            idx = shot["index"]
            frame_path = os.path.join(out_dir, f"frame_{idx}.jpg")
            cmd = [
                gflow_bin, "image", "t2i", shot["image_prompt"],
                "--aspect", aspect,
                "--model", image_model,
                "--out-file", frame_path,
            ]
            if args.project:
                cmd.extend(["--project", args.project])
            run_cmd(cmd, args.dry_run)
        print(f"生圖階段完成，請先檢查 {out_dir}\\frame_*.* 構圖與材質。")

    # 階段 2: 預算熔斷檢查 + 圖生影片
    if args.stage in ("videos", "all"):
        log_data = load_json(args.log_file) if os.path.exists(args.log_file) else []
        entry = find_log_entry(log_data, args.clip_id)
        used = int(entry.get("flow_credits_used", 0)) if entry else 0
        planned_cost = len(target_shots) * est_per_shot

        if used + planned_cost > cap:
            print(
                f"預算熔斷中止: {args.clip_id} 已用 {used} 點 + 預估 {planned_cost} 點 "
                f"= {used + planned_cost} 點，超過上限 {cap} 點！",
                file=sys.stderr,
            )
            sys.exit(2)

        for shot in target_shots:
            idx = shot["index"]
            frame_path = find_frame_file(out_dir, idx)
            if not frame_path:
                if args.dry_run:
                    frame_path = os.path.join(out_dir, f"frame_{idx}.jpg")
                else:
                    print(
                        f"錯誤: 找不到首幀圖 {out_dir}\\frame_{idx}.({', '.join(IMAGE_EXTS)})，請先跑 --stage images",
                        file=sys.stderr,
                    )
                    sys.exit(1)

            video_path = os.path.join(out_dir, f"{idx}.mp4")
            cmd = [
                gflow_bin, "video", "i2v", frame_path, shot["video_prompt"],
                "--aspect", aspect,
                "--model", video_model,
                "--out-file", video_path,
            ]
            if args.project:
                cmd.extend(["--project", args.project])
            run_cmd(cmd, args.dry_run)

            # 每成功一段就即時更新點數紀錄，避免中途失敗漏記
            used += est_per_shot
            if not args.dry_run and entry is not None:
                entry["flow_credits_used"] = used
                save_json(args.log_file, log_data)

        print(f"影片階段完成: 累計估算已用 {used}/{cap} 點。")
        print(f"下一步合成與上傳: python stitch.py {out_dir}")


if __name__ == "__main__":
    main()
