#!/usr/bin/env python3
"""
合成 Shorts 影片：統一縮放裁切為 1080x1920、30fps、H.264 + AAC。

功能:
- 自動偵測 clips/<ID>/ 下的 1.mp4, 2.mp4, ... (按數字排序，不限段數)
- 支援 --trim-sec N（或讀取 scripts/<ID>.json 的 clip_trim_sec），自動裁取每段前 N 秒做快剪
- 音軌處理:
  - 預設保留各片段原音軌 (適合 Flow 生成的原生 ASMR 音效)；若某段沒有音軌則自動補對應長度的靜音
  - 若存在 audio.mp3 且加上 --audio-mode replace，則完全替換成 audio.mp3
  - 若存在 audio.mp3 且加上 --audio-mode mix，則將原音軌與 audio.mp3 混音 (bg 音量 0.25)
- 若存在 scripts/<ID>.json，合成完會印出對應的 aryan877/youtube-uploader 指令；
  加上 --upload 則直接呼叫該 CLI 上傳 (預設 --privacy private 與 --synthetic-media true)

用法:
  python stitch.py clips/A2
  python stitch.py clips/A2 --trim-sec 4.0
  python stitch.py clips/A2 --audio-mode mix --upload --profile main
"""

import argparse
import json
import os
import re
import shutil
import subprocess
import sys


def has_audio_stream(video_path: str) -> bool:
    cmd = [
        "ffprobe", "-v", "error",
        "-select_streams", "a:0",
        "-show_entries", "stream=codec_type",
        "-of", "csv=p=0",
        video_path,
    ]
    res = subprocess.run(cmd, capture_output=True, text=True, check=False)
    return bool(res.stdout.strip())


def get_video_duration(video_path: str) -> float:
    cmd = [
        "ffprobe", "-v", "error",
        "-show_entries", "format=duration",
        "-of", "default=noprint_wrappers=1:nokey=1",
        video_path,
    ]
    res = subprocess.run(cmd, capture_output=True, text=True, check=True)
    return float(res.stdout.strip())


def find_numbered_clips(folder: str) -> list[str]:
    pattern = re.compile(r"^(\d+)\.mp4$")
    matched = []
    for name in os.listdir(folder):
        m = pattern.match(name)
        if m:
            matched.append((int(m.group(1)), os.path.join(folder, name)))
    matched.sort(key=lambda x: x[0])
    return [path for _, path in matched]


def build_ffmpeg_cmd(
    clips: list[str],
    output: str,
    external_audio: str | None,
    audio_mode: str,
    trim_sec: float | None,
) -> list[str]:
    cmd = ["ffmpeg", "-y"]
    for c in clips:
        if trim_sec and trim_sec > 0:
            cmd.extend(["-t", f"{trim_sec:.3f}"])
        cmd.extend(["-i", c])

    use_ext = bool(external_audio and os.path.exists(external_audio) and audio_mode in ("replace", "mix"))
    ext_idx = len(clips)
    if use_ext:
        cmd.extend(["-i", external_audio])

    filter_parts = []
    concat_inputs = []
    keep_native_audio = not (use_ext and audio_mode == "replace")

    for i, c in enumerate(clips):
        filter_parts.append(
            f"[{i}:v]scale=1080:1920:force_original_aspect_ratio=increase,"
            f"crop=1080:1920,fps=30,setsar=1[v{i}]"
        )
        if keep_native_audio:
            if has_audio_stream(c):
                filter_parts.append(
                    f"[{i}:a]aformat=sample_rates=48000:channel_layouts=stereo[a{i}]"
                )
            else:
                dur = get_video_duration(c)
                if trim_sec and trim_sec > 0:
                    dur = min(dur, trim_sec)
                filter_parts.append(
                    f"anullsrc=r=48000:cl=stereo:d={dur:.3f}[a{i}]"
                )
            concat_inputs.append(f"[v{i}][a{i}]")
        else:
            concat_inputs.append(f"[v{i}]")

    n = len(clips)
    if keep_native_audio:
        filter_parts.append(f"{''.join(concat_inputs)}concat=n={n}:v=1:a=1[vout][anative]")
        if use_ext and audio_mode == "mix":
            filter_parts.append(
                f"[{ext_idx}:a]aformat=sample_rates=48000:channel_layouts=stereo,volume=0.25[aext]"
            )
            filter_parts.append(
                "[anative][aext]amix=inputs=2:duration=first:dropout_transition=2[aout]"
            )
            audio_map = "[aout]"
        else:
            audio_map = "[anative]"
    else:
        filter_parts.append(f"{''.join(concat_inputs)}concat=n={n}:v=1:a=0[vout]")
        audio_map = f"{ext_idx}:a"

    cmd.extend(
        [
            "-filter_complex", ";".join(filter_parts),
            "-map", "[vout]",
            "-map", audio_map,
            "-c:v", "libx264", "-pix_fmt", "yuv420p",
            "-c:a", "aac", "-b:a", "192k",
            "-movflags", "+faststart",
        ]
    )
    if use_ext and audio_mode == "replace":
        cmd.append("-shortest")
    cmd.append(output)
    return cmd


def load_upload_meta(clip_id: str) -> dict:
    meta_path = os.path.join("scripts", f"{clip_id}.json")
    if not os.path.exists(meta_path):
        return {}
    with open(meta_path, "r", encoding="utf-8") as f:
        return json.load(f)


def build_uploader_cmd(video_path: str, meta: dict, profile: str, privacy: str) -> list[str]:
    title = meta.get("title", os.path.basename(os.path.dirname(video_path)))
    description = meta.get("description", "")
    tags = meta.get("tags", [])

    cmd = [
        "youtube-uploader", "upload", video_path,
        "--profile", profile,
        "--title", title,
        "--privacy", privacy,
        "--made-for-kids", "false",
        "--synthetic-media", "true",
        "--chunk-size-mb", "128",
    ]
    if description:
        cmd.extend(["--description", description])
    if tags:
        cmd.extend(["--tags", ",".join(tags) if isinstance(tags, list) else str(tags)])
    return cmd


def main() -> None:
    parser = argparse.ArgumentParser(description="Stitch numbered Flow clips into a 9:16 Short.")
    parser.add_argument("folder", help="片段資料夾路徑，例如 clips/A2")
    parser.add_argument(
        "--trim-sec",
        type=float,
        default=None,
        help="每段只取前幾秒做快剪 (未指定時自動讀 scripts/<ID>.json 的 clip_trim_sec)",
    )
    parser.add_argument(
        "--audio-mode",
        choices=("native", "mix", "replace"),
        default="native",
        help="音軌模式: native=保留原片 ASMR(預設), mix=原音+audio.mp3(0.25), replace=完全使用 audio.mp3",
    )
    parser.add_argument("--upload", action="store_true", help="合成完直接呼叫 youtube-uploader 上傳")
    parser.add_argument("--profile", default="main", help="youtube-uploader 的 OAuth profile 名稱 (預設 main)")
    parser.add_argument("--privacy", default="private", choices=("private", "unlisted", "public"))
    args = parser.parse_args()

    clips = find_numbered_clips(args.folder)
    if not clips:
        print(f"錯誤: 在 {args.folder} 找不到 1.mp4, 2.mp4... 片段", file=sys.stderr)
        sys.exit(1)

    clip_id = os.path.basename(os.path.normpath(args.folder))
    meta = load_upload_meta(clip_id)
    trim_sec = args.trim_sec if args.trim_sec is not None else meta.get("clip_trim_sec")

    external_audio = os.path.join(args.folder, "audio.mp3")
    output = os.path.join(args.folder, "final_short.mp4")

    cmd = build_ffmpeg_cmd(clips, output, external_audio, args.audio_mode, trim_sec)
    subprocess.run(cmd, check=True)
    print(f"完成合成: {output} (片段數={len(clips)}, 每段裁切={trim_sec or '完整'}, 音軌模式={args.audio_mode})")

    upload_cmd = build_uploader_cmd(output, meta, args.profile, args.privacy)
    print("上傳指令:")
    print(" ".join(subprocess.list2cmdline([arg]) for arg in upload_cmd))

    if args.upload:
        if not shutil.which("youtube-uploader"):
            print("錯誤: 找不到 youtube-uploader 指令，請確認已安裝並啟動虛擬環境。", file=sys.stderr)
            sys.exit(1)
        subprocess.run(upload_cmd, check=True)


if __name__ == "__main__":
    main()
