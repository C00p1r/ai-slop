import subprocess, sys, os

folder = sys.argv[1]  # 用法: python stitch.py clips/A1
clips = [os.path.join(folder, f"{i}.mp4") for i in (1, 2, 3)]
audio = os.path.join(folder, "audio.mp3")
output = os.path.join(folder, "final_short.mp4")

# 統一縮放裁切為 1080x1920、30fps 並串接，最後疊加音軌並以最短長度截斷
cmd = [
    "ffmpeg", "-y",
    "-i", clips[0], "-i", clips[1], "-i", clips[2], "-i", audio,
    "-filter_complex",
    "[0:v]scale=1080:1920:force_original_aspect_ratio=increase,crop=1080:1920,fps=30,setsar=1[v0];"
    "[1:v]scale=1080:1920:force_original_aspect_ratio=increase,crop=1080:1920,fps=30,setsar=1[v1];"
    "[2:v]scale=1080:1920:force_original_aspect_ratio=increase,crop=1080:1920,fps=30,setsar=1[v2];"
    "[v0][v1][v2]concat=n=3:v=1:a=0[vout]",
    "-map", "[vout]", "-map", "3:a",
    "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac",
    "-shortest", output
]
subprocess.run(cmd, check=True)
print(f"完成：{output}")
