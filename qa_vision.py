#!/usr/bin/env python3
"""
qa_vision.py - AI Shorts (ai-slop) 視覺品質與連貫性品管腳本（Gemini Flash API 免費層適用）

支援三種模式：
  1. --mode continuity：一次傳入所有靜態參考圖（frame_1..N.jpg），搭配 --script 讀取 visual_bible，
     檢查「像不像同一部影片」（單一主角、桌面/盤子、光線方向與色溫、視角比例、單張瑕疵），
     並強制輸出每張圖的客觀畫面描述（shot_descriptions），避免把 prompt 誤認成實際成品。
  2. --mode frame：檢查單張靜態參考圖 (frame_*.jpg)，確認構圖/道具沒壞掉並輸出客觀描述。
  3. --mode timeline（預設）：檢查 4×4 fps=2 時間軸拼貼圖 (*_timeline.jpg，每格 0.5 秒)，
     抓出穿幫、重複動作、物件增生，並回傳建議裁切區間 (best_start_s / best_end_s)。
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
    observed_scene: str = Field(
        default="",
        description="純客觀逐項描述圖片中實際看到的內容（甜點完整/切開、表面顏色、實際道具如壺/篩/湯匙、桌面與盤子顏色；嚴禁腦補 prompt）",
    )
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


class ShotObservation(BaseModel):
    shot_index: int = Field(description="1-based 鏡頭編號")
    observed_scene: str = Field(
        description="純客觀描述這張圖實際看到的內容：甜點狀態（完整/已淋醬/撒粉/切開）、手中或畫面頂部的道具（玻璃壺/篩子/湯匙/無）、桌面與盤子顏色"
    )


class ContinuityCheck(BaseModel):
    dimension: Literal[
        "hero_continuity",
        "surface_and_props",
        "lighting_and_tone",
        "scale_and_angle",
        "image_quality",
    ] = Field(description="檢驗維度")
    status: Literal["MATCH", "MISMATCH"] = Field(description="是否符合連貫性要求")
    affected_shots: List[int] = Field(
        default_factory=list, description="出問題的鏡頭編號（1-based）"
    )
    note: str = Field(description="具體說明差異點或合格原因（繁體中文）")


class ContinuityResult(BaseModel):
    files: List[str] = Field(default_factory=list, description="檢驗的檔案清單")
    shot_descriptions: List[ShotObservation] = Field(
        default_factory=list, description="每張圖的客觀畫面描述"
    )
    verdict: Literal["PASS", "REJECT"] = Field(
        description="PASS=全部像同一部影片且無明顯瑕疵；REJECT=有跨鏡頭不連貫或嚴重瑕疵，必須重抽"
    )
    score: int = Field(ge=1, le=10, description="1-10 整體連貫與品質評分")
    checks: List[ContinuityCheck] = Field(
        default_factory=list, description="5 項標準檢查結果"
    )
    regenerate_shots: List[int] = Field(
        default_factory=list, description="建議免費重抽的鏡頭編號（1-based）"
    )
    summary: str = Field(description="2-3 句繁體中文總結與修正建議")


TIMELINE_PROMPT_TEMPLATE = """你是 AI 烘焙/料理短影音（YouTube Shorts, 9:16）的嚴格視覺品管員。
這是一張由 ffmpeg `fps=2,tile=4x4` 產生的 **4×4 時間軸拼貼圖**：
- 閱讀順序：**由左至右、由上而下**，共 16 格（Tile 1 ~ Tile 16）。
- 每格代表 **0.5 秒**：
  - Row 1: Tile 1 (0.0-0.5s), Tile 2 (0.5-1.0s), Tile 3 (1.0-1.5s), Tile 4 (1.5-2.0s)
  - Row 2: Tile 5 (2.0-2.5s), Tile 6 (2.5-3.0s), Tile 7 (3.0-3.5s), Tile 8 (3.5-4.0s)
  - Row 3: Tile 9 (4.0-4.5s), Tile 10 (4.5-5.0s), Tile 11 (5.0-5.5s), Tile 12 (5.5-6.0s)
  - Row 4: Tile 13 (6.0-6.5s), Tile 14 (6.5-7.0s), Tile 15 (7.0-7.5s), Tile 16 (7.5-8.0s)

預期動作描述：{action}

請先在 `observed_scene` **純客觀描述實際畫面內容**（不要腦補預期動作），再仔細逐格檢查：
1. **數量異常 / 物件憑空增生**
2. **動作重複 / 倒帶重置**
3. **手部、手套、餐具穿幫**
4. **物理合理性**
5. **鏡頭穩定性**

判定標準：
- 核心動作嚴重錯誤 → `REJECT`。
- 局部瑕疵但有 **連續至少 1.5 秒** 乾淨片段 → `TRIM`，填 `best_start_s` / `best_end_s`。
- 整體流暢自然 → `PASS`，填最精華的 `best_start_s` / `best_end_s`（建議 1.8~3.0 秒）。

請以 JSON 格式輸出結果，所有文字使用繁體中文。"""

FRAME_PROMPT_TEMPLATE = """你是 AI 烘焙/料理短影音（YouTube Shorts, 9:16）的視覺品管員。
這是一張用來當作 image-to-video 起點的 **靜態參考圖**。

預期畫面描述：{action}

請務必先在 `observed_scene` **純客觀描述你實際看到的畫面**（絕對不可照抄預期描述！要寫清楚：甜點是完整還是切開、表面顏色、有哪些實際道具如玻璃壺/細篩/湯匙/無、桌面與盤子材質顏色），再檢查：
1. 實際畫面是否與預期描述相符（不符請直接給 `REJECT`）。
2. 是否有明顯 AI 瑕疵（手部/手指變形、器皿融化或懸空、多餘物件、亂碼文字/浮水印）。
3. 光線與質感是否適合直接丟進 veo 做圖生影片。

請以 JSON 格式輸出結果（best_start_s / best_end_s 填 null），所有文字使用繁體中文。"""

CONTINUITY_PROMPT_TEMPLATE = """你是 AI 短影音（YouTube Shorts, 9:16）的**跨鏡頭連貫性導演兼品管員**。
接下來我會依序傳入同一部影片的 **{count} 張靜態參考圖**（Shot 1 ~ Shot {count}）。
{bible_block}

**第一步（最重要）**：請先在 `shot_descriptions` **純客觀逐張寫出每一張圖實際看到什麼**（甜點狀態：完整/已淋醬/撒粉/切開；道具：玻璃壺/細篩/湯匙/無；桌面與盤子顏色），絕不腦補！

**第二步**：嚴格判斷這 {count} 張圖拼起來像不像「同一部影片、同一個主角、同一間店、同一個下午拍出來的」？
請依以下 5 個優先維度逐項給出 `MATCH` 或 `MISMATCH`：
1. `hero_continuity`（主題與單一主角一致）：全部鏡頭是不是明顯在拍同一個甜點／主角，且狀態演進合理（不可出現兩張重複都是淋醬或無故倒退）？
2. `surface_and_props`（桌面、盤子與道具一致）：桌面材質、木紋顏色、盤子顏色/形狀/邊緣花紋、器具風格是否統一？
3. `lighting_and_tone`（光線方向與色溫一致）：主光方向、陰影方向與色溫是否統一？
4. `scale_and_angle`（構圖比例與視角一致）：主角相對大小、俯拍角度是否合理銜接？
5. `image_quality`（單張畫面 AI 瑕疵）：有無手部變形、器皿懸空/融化、亂碼文字或浮水印？

判定標準：
- 只要 `hero_continuity`、`surface_and_props` 或 `lighting_and_tone` 有任一項 `MISMATCH`，整體 `verdict` **必須為 `REJECT`**。
- 5 項全部 `MATCH` 才給 `PASS`。

請以 JSON 格式輸出結果，所有文字使用繁體中文。"""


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


def load_script_bible(script_path: str) -> str:
    if not script_path:
        return ""
    p = Path(script_path)
    if not p.is_file():
        print(f"[警告] 找不到腳本檔案：{script_path}，將不帶入 visual_bible", file=sys.stderr)
        return ""
    data = json.loads(p.read_text(encoding="utf-8"))
    theme = data.get("theme", "")
    bible = data.get("visual_bible")
    lines = []
    if theme:
        lines.append(f"影片主題：{theme}")
    if isinstance(bible, dict) and bible:
        lines.append("視覺鎖定基準（Visual Bible）：")
        for k, v in bible.items():
            lines.append(f"- {k}: {v}")
    return "\n".join(lines)


def _generate_with_retry(
    client: genai.Client,
    model: str,
    contents: list,
    config: types.GenerateContentConfig,
    label: str,
    max_retries: int = 3,
) -> str:
    last_err: Optional[Exception] = None
    for attempt in range(1, max_retries + 1):
        try:
            response = client.models.generate_content(
                model=model,
                contents=contents,
                config=config,
            )
            return response.text
        except Exception as exc:
            last_err = exc
            msg = str(exc)
            if "429" in msg or "RESOURCE_EXHAUSTED" in msg or "quota" in msg.lower():
                wait_s = 15 * attempt
                print(
                    f"[限流] {label} 觸發 429，等待 {wait_s}s 後重試 ({attempt}/{max_retries})...",
                    file=sys.stderr,
                )
                time.sleep(wait_s)
            elif attempt < max_retries:
                wait_s = 4 * attempt
                print(
                    f"[重試] {label} 失敗：{exc}，等待 {wait_s}s...",
                    file=sys.stderr,
                )
                time.sleep(wait_s)
            else:
                break
    raise RuntimeError(f"檢查 {label} 失敗：{last_err}")


def inspect_image(
    client: genai.Client,
    image_path: Path,
    model: str,
    mode: str,
    action: str,
) -> QAResult:
    image_bytes = image_path.read_bytes()
    mime_type = guess_mime_type(image_path)

    template = TIMELINE_PROMPT_TEMPLATE if mode == "timeline" else FRAME_PROMPT_TEMPLATE
    prompt = template.format(action=action or "（未指定，請依畫面自然動作與物理合理性判斷）")

    contents = [
        types.Part.from_bytes(data=image_bytes, mime_type=mime_type),
        prompt,
    ]
    config = types.GenerateContentConfig(
        response_mime_type="application/json",
        response_schema=QAResult,
    )
    text = _generate_with_retry(client, model, contents, config, image_path.name)
    result = QAResult.model_validate_json(text)
    result.file = str(image_path)
    return result


def inspect_continuity(
    client: genai.Client,
    image_paths: List[Path],
    model: str,
    script_path: str,
) -> ContinuityResult:
    bible_block = load_script_bible(script_path)
    prompt = CONTINUITY_PROMPT_TEMPLATE.format(
        count=len(image_paths),
        bible_block=bible_block or "（未指定 visual_bible，請直接比較各張圖之間是否像同一部影片）",
    )

    contents: list = []
    for idx, p in enumerate(image_paths, start=1):
        contents.append(f"Shot {idx} ({p.name}):")
        contents.append(
            types.Part.from_bytes(data=p.read_bytes(), mime_type=guess_mime_type(p))
        )
    contents.append(prompt)

    config = types.GenerateContentConfig(
        response_mime_type="application/json",
        response_schema=ContinuityResult,
    )
    text = _generate_with_retry(
        client, model, contents, config, f"continuity({len(image_paths)} frames)"
    )
    result = ContinuityResult.model_validate_json(text)
    result.files = [str(p) for p in image_paths]
    return result


def print_human_report(res: QAResult) -> None:
    window = ""
    if res.best_start_s is not None and res.best_end_s is not None:
        window = f" | 建議片段：{res.best_start_s:.1f}s -> {res.best_end_s:.1f}s"
    print(f"\n[{res.verdict}] {res.file} (評分: {res.score}/10){window}")
    if res.observed_scene:
        print(f"  實際畫面：{res.observed_scene}")
    print(f"  結論：{res.summary}")
    if res.issues:
        print("  問題：")
        for issue in res.issues:
            print(f"    - {issue}")
    if res.tile_issues:
        print("  逐格異常：")
        for ti in res.tile_issues:
            print(f"    - Tile {ti.tile_index} ({ti.time_range_s}): {ti.issue}")


def print_continuity_report(res: ContinuityResult) -> None:
    print(f"\n[{res.verdict}] 跨鏡頭連貫性檢驗 ({len(res.files)} 張) | 評分: {res.score}/10")
    if res.shot_descriptions:
        print("  實際畫面逐張描述：")
        for obs in res.shot_descriptions:
            print(f"    - Shot {obs.shot_index}: {obs.observed_scene}")
    print(f"  結論：{res.summary}")
    if res.regenerate_shots:
        print(f"  建議重抽鏡頭：Shot {', '.join(map(str, res.regenerate_shots))}")
    for c in res.checks:
        shots = f" (Shot {', '.join(map(str, c.affected_shots))})" if c.affected_shots else ""
        print(f"  - [{c.status}] {c.dimension}{shots}: {c.note}")


def main() -> None:
    load_dotenv_fallback()

    parser = argparse.ArgumentParser(
        description="使用 Gemini Flash API（免費層可用）檢查 AI Shorts 圖片連貫性與 4x4 時間軸"
    )
    parser.add_argument("images", nargs="+", help="圖片路徑或萬用字元")
    parser.add_argument(
        "--mode",
        choices=["timeline", "frame", "continuity"],
        default="timeline",
        help="continuity=跨鏡頭連貫性檢查（多張 frame 一起看）；frame=單張參考圖；timeline=4x4 時間軸（預設）",
    )
    parser.add_argument(
        "--action",
        default="",
        help="該鏡頭的預期動作描述（timeline/frame 模式用）",
    )
    parser.add_argument(
        "--script",
        default="",
        help="腳本 JSON 路徑（continuity 模式可選填，自動讀取 visual_bible）",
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
        help="選擇性輸出 JSON 報告路徑",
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

    if args.mode == "continuity":
        print(f"正在進行跨鏡頭連貫性檢查 ({len(image_paths)} 張, model={args.model})...")
        cres = inspect_continuity(client, image_paths, args.model, args.script)
        print_continuity_report(cres)
        if args.out:
            out_path = Path(args.out)
            out_path.parent.mkdir(parents=True, exist_ok=True)
            out_path.write_text(
                json.dumps(cres.model_dump(), ensure_ascii=False, indent=2),
                encoding="utf-8",
            )
            print(f"\n已儲存 JSON 報告：{out_path}")
        return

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
