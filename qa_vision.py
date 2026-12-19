#!/usr/bin/env python3
"""
qa_vision.py - AI Shorts (ai-slop) 視覺品管腳本（Gemini Flash API 免費層適用）

用途：
  1. 檢查 gflow 生成的單張參考圖 (frame_*.jpg)，確認構圖/道具沒壞掉再花 Flow 額度生影片。
  2. 檢查 ffmpeg 轉出的 4×4 fps=2 時間軸拼貼圖 (*_timeline.jpg，每格 0.5 秒)，
     抓出穿幫、重複動作（例如連打兩顆蛋、多出蛋黃）、手部變形，並回傳建議裁切區間 (start_s / end_s)。

安裝需求：
  pip install -U google-genai pydantic

環境變數設定（二選一）：
  1. 建立 ai-slop/.env（記得確認 .gitignore 包含 .env），內容：GEMINI_API_KEY=你的_AI_Studio_免費_API_Key
  2. 或直接設環境變數（Windows PowerShell）：$env:GEMINI_API_KEY = "你的_AI_Studio_免費_API_Key"

使用範例：
  # 單張時間軸檢查（預設 gemini-3.5-flash-lite，免費層 15 RPM、速度快不易逾時）
  python qa_vision.py clips/A2_v2/shot4_v2_timeline.jpg --action "單次打一顆蛋進鋼盆"

  # 批次檢查並輸出 JSON 報告（預設每張間隔 5 秒，符合 Free Tier 15 RPM）
  python qa_vision.py clips/A2_v2/shot4_v2_timeline.jpg clips/A2_v2/shot5b_timeline.jpg clips/A2_v2/shot5c_timeline.jpg --out clips/A2_v2/qa_report.json

  # 檢查單張參考圖（nano2 frame）
  python qa_vision.py clips/A2_v2/frame_5b.jpg --mode frame --action "俯拍 55 度，將抹茶麵糊倒入長條烤模"
"""

from __future__ import annotations

import argparse
import glob
import json
import mimetypes
import os
import sys
import time
from pathlib import Path
from typing import List, Literal, Optional

from pydantic import BaseModel, Field

try:
    from google import genai
    from google.genai import types
except ImportError:
    print(
        "缺少套件 google-genai，請先執行：pip install -U google-genai pydantic",
        file=sys.stderr,
    )
    sys.exit(1)


class TileIssue(BaseModel):
    tile_index: int = Field(description="1 到 16 的格子編號（左上角為 1，右下角為 16）")
    time_range_s: str = Field(description="該格對應時間，例如 '1.5-2.0s'")
    issue: str = Field(description="發現的具體問題，例如：多出第二顆蛋黃、手部穿幫、動作重置")


class QAResult(BaseModel):
    file: str = Field(default="", description="檔案路徑")
    verdict: Literal["PASS", "TRIM", "REJECT"] = Field(
        description="PASS=整體可用；TRIM=有局部瑕疵但可裁切出乾淨片段；REJECT=嚴重穿幫或物理錯誤建議整段捨棄"
    )
    score: int = Field(ge=1, le=10, description="1-10 可用度評分")
    best_start_s: Optional[float] = Field(
        default=None, description="建議裁切起點（秒），REJECT 時為 null"
    )
    best_end_s: Optional[float] = Field(
        default=None, description="建議裁切終點（秒），REJECT 時為 null"
    )
    issues: List[str] = Field(default_factory=list, description="問題摘要列表（繁體中文）")
    tile_issues: List[TileIssue] = Field(default_factory=list, description="逐格異常紀錄")
    summary: str = Field(description="1-2 句繁體中文品管結論與建議")


TIMELINE_PROMPT_TEMPLATE = """你是 AI 烘焙/料理短影音（YouTube Shorts, 9:16）的嚴格視覺品管員。
這是一張由 ffmpeg `fps=2,tile=4x4` 產生的 **4×4 時間軸拼貼圖**：
- 閱讀順序：**由左至右、由上而下**，共 16 格（Tile 1 ~ Tile 16）。
- 每格代表 **0.5 秒**：
  - Row 1: Tile 1 (0.0-0.5s), Tile 2 (0.5-1.0s), Tile 3 (1.0-1.5s), Tile 4 (1.5-2.0s)
  - Row 2: Tile 5 (2.0-2.5s), Tile 6 (2.5-3.0s), Tile 7 (3.0-3.5s), Tile 8 (3.5-4.0s)
  - Row 3: Tile 9 (4.0-4.5s), Tile 10 (4.5-5.0s), Tile 11 (5.0-5.5s), Tile 12 (5.5-6.0s)
  - Row 4: Tile 13 (6.0-6.5s), Tile 14 (6.5-7.0s), Tile 15 (7.0-7.5s), Tile 16 (7.5-8.0s)

預期動作描述：{action}

請仔細**逐格檢查**以下項目，不要放過細微穿幫：
1. **數量異常 / 物件憑空增生**：例如盆中蛋黃數量從 7 顆變成 8 顆、又多出第二顆、烤模或碗數量突然改變。
2. **動作重複 / 倒帶重置**：例如「應該只打一顆蛋」卻打兩次；倒完麵糊又憑空退回倒之前。
3. **手部、手套、餐具穿幫**：多手指、手指融合、手套換色或消失、碗穿過桌面。
4. **物理合理性**：液體/麵糊方向違反重力、蒸氣或火焰形狀異常。
5. **鏡頭穩定性**：有無不需要的突然跳鏡或劇烈變形。

判定標準：
- 如果「預期核心動作本身」出現嚴重錯誤（例如打蛋多出蛋黃且畫面一直停留在錯誤狀態），請給 `REJECT`。
- 如果前後有穿幫、但中間有 **連續至少 1.5 秒** 完全乾淨且動作自然的區間，請給 `TRIM`，並精確填寫 `best_start_s` 和 `best_end_s`。
- 如果整體都流暢自然，請給 `PASS`，並填寫最精華的 `best_start_s` 和 `best_end_s`（建議 1.8~3.0 秒）。

請以 JSON 格式輸出結果，所有文字使用繁體中文。"""

FRAME_PROMPT_TEMPLATE = """你是 AI 烘焙/料理短影音（YouTube Shorts, 9:16）的視覺品管員。
這是一張用來當作 image-to-video 起點的 **靜態參考圖**。

預期畫面描述：{action}

請檢查：
1. 構圖、視角與主體是否符合預期。
2. 是否有明顯 AI 瑕疵（手部/手指變形、器皿融化或懸空、多餘物件、亂碼文字/浮水印）。
3. 光線、質感與背景一致性是否適合直接丟進 veo 做圖生影片。

判定標準：
- `PASS`：可直接使用。
- `TRIM`：有輕微瑕疵但尚可考慮使用（請說明風險）。
- `REJECT`：建議重生成參考圖，不要浪費影片額度。

請以 JSON 格式輸出結果（best_start_s / best_end_s 填 null），所有文字使用繁體中文。"""


def load_dotenv_fallback() -> None:
    """無須額外套件，自動讀取腳本同層或當前工作目錄的 .env。"""
    candidates = [Path(__file__).resolve().parent / ".env", Path.cwd() / ".env"]
    seen = set()
    for env_path in candidates:
        if env_path in seen or not env_path.is_file():
            continue
        seen.add(env_path)
        for raw_line in env_path.read_text(encoding="utf-8-sig").splitlines():
            line = raw_line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, val = line.split("=", 1)
            key = key.strip()
            val = val.strip().strip('"').strip("'")
            if key and key not in os.environ:
                os.environ[key] = val


def guess_mime_type(path: Path) -> str:
    mime, _ = mimetypes.guess_type(str(path))
    return mime or "image/jpeg"


def expand_inputs(raw_inputs: List[str]) -> List[Path]:
    paths: List[Path] = []
    for item in raw_inputs:
        matched = sorted(glob.glob(item))
        if matched:
            paths.extend(Path(m) for m in matched if Path(m).is_file())
        else:
            p = Path(item)
            if p.is_file():
                paths.append(p)
            else:
                print(f"[警告] 找不到檔案：{item}", file=sys.stderr)
    return paths


def inspect_image(
    client: genai.Client,
    image_path: Path,
    model: str,
    mode: str,
    action: str,
    max_retries: int = 3,
) -> QAResult:
    image_bytes = image_path.read_bytes()
    mime_type = guess_mime_type(image_path)

    template = TIMELINE_PROMPT_TEMPLATE if mode == "timeline" else FRAME_PROMPT_TEMPLATE
    prompt = template.format(action=action or "（未指定，請依畫面自然動作與物理合理性判斷）")

    contents = [
        types.Part.from_bytes(data=image_bytes, mime_type=mime_type),
        prompt,
    ]
    # 不設 temperature，以相容 gemini-3.8-flash 等不支援自訂取樣參數的模型
    config = types.GenerateContentConfig(
        response_mime_type="application/json",
        response_schema=QAResult,
    )

    last_err: Optional[Exception] = None
    for attempt in range(1, max_retries + 1):
        try:
            response = client.models.generate_content(
                model=model,
                contents=contents,
                config=config,
            )
            result = QAResult.model_validate_json(response.text)
            result.file = str(image_path)
            return result
        except Exception as exc:
            last_err = exc
            msg = str(exc)
            if "429" in msg or "RESOURCE_EXHAUSTED" in msg or "quota" in msg.lower():
                wait_s = 15 * attempt
                print(
                    f"[限流] {image_path.name} 觸發 429，等待 {wait_s}s 後重試 ({attempt}/{max_retries})...",
                    file=sys.stderr,
                )
                time.sleep(wait_s)
            elif attempt < max_retries:
                wait_s = 4 * attempt
                print(
                    f"[重試] {image_path.name} 失敗：{exc}，等待 {wait_s}s...",
                    file=sys.stderr,
                )
                time.sleep(wait_s)
            else:
                break

    raise RuntimeError(f"檢查 {image_path} 失敗：{last_err}")


def print_human_report(res: QAResult) -> None:
    window = ""
    if res.best_start_s is not None and res.best_end_s is not None:
        window = f" | 建議片段：{res.best_start_s:.1f}s -> {res.best_end_s:.1f}s"
    print(f"\n[{res.verdict}] {res.file} (評分: {res.score}/10){window}")
    print(f"  結論：{res.summary}")
    if res.issues:
        print("  問題：")
        for issue in res.issues:
            print(f"    - {issue}")
    if res.tile_issues:
        print("  逐格異常：")
        for ti in res.tile_issues:
            print(f"    - Tile {ti.tile_index} ({ti.time_range_s}): {ti.issue}")


def main() -> None:
    load_dotenv_fallback()

    parser = argparse.ArgumentParser(
        description="使用 Gemini Flash API（免費層可用）檢查 AI Shorts 圖片與 4x4 時間軸"
    )
    parser.add_argument("images", nargs="+", help="圖片路徑或萬用字元（例如 clips/A2_v2/*_timeline.jpg）")
    parser.add_argument(
        "--mode",
        choices=["timeline", "frame"],
        default="timeline",
        help="timeline=4x4 fps=2 時間軸拼貼圖（預設）；frame=單張參考圖",
    )
    parser.add_argument(
        "--action",
        default="",
        help="該鏡頭的預期動作描述（例如：單次打蛋入鋼盆、抹茶麵糊倒入長條模）",
    )
    parser.add_argument(
        "--model",
        default=os.environ.get("GEMINI_QA_MODEL", "gemini-3.5-flash-lite"),
        help="模型 ID（預設 gemini-3.5-flash-lite，免費層 15 RPM）",
    )
    parser.add_argument(
        "--sleep",
        type=float,
        default=5.0,
        help="多張圖之間的間隔秒數（預設 5s，符合 Free Tier 15 RPM 限制）",
    )
    parser.add_argument(
        "--out",
        default="",
        help="選擇性輸出 JSON 報告路徑（例如 clips/A2_v2/qa_report.json）",
    )
    args = parser.parse_args()

    api_key = os.environ.get("GEMINI_API_KEY") or os.environ.get("GOOGLE_API_KEY")
    if not api_key:
        print(
            "找不到 GEMINI_API_KEY 環境變數。\n"
            "請先到 https://aistudio.google.com/apikey 建立免費 Key，再放進 ai-slop/.env 或設定：\n"
            "  Windows PowerShell: $env:GEMINI_API_KEY = \"你的Key\"\n"
            "  CMD: set GEMINI_API_KEY=你的Key",
            file=sys.stderr,
        )
        sys.exit(1)

    image_paths = expand_inputs(args.images)
    if not image_paths:
        print("沒有找到可檢查的圖片。", file=sys.stderr)
        sys.exit(1)

    client = genai.Client(api_key=api_key)
    results: List[QAResult] = []

    for idx, path in enumerate(image_paths):
        if idx > 0 and args.sleep > 0:
            time.sleep(args.sleep)
        print(f"正在檢查 ({idx + 1}/{len(image_paths)})：{path.name} (model={args.model})...")
        res = inspect_image(
            client=client,
            image_path=path,
            model=args.model,
            mode=args.mode,
            action=args.action,
        )
        results.append(res)
        print_human_report(res)

    if args.out:
        out_path = Path(args.out)
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(
            json.dumps([r.model_dump() for r in results], ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
        print(f"\n已儲存 JSON 報告：{out_path}")


if __name__ == "__main__":
    main()
