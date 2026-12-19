# AI Shorts 腳本設計指令（給腳本規劃 AI 看）

> 依 Google Veo 3.1 Prompting Guide 與多鏡一致性製作規範改寫，適用於 `gflow`（`nano2` 靜態參考圖 + `veo-lite` 圖生影片）流程。

## 1. 核心鐵律（違反任一條直接重寫）

1. **一部片只有一個主角（One Hero, One Story）**
   - 禁止把多種毫不相干的甜點/主題混剪成拼盤，除非影片主題明確設定為「多款對比合集」且**桌面、盤子、光線 100% 鎖死同一套**。
   - 正例：`鏡面咖啡提拉米蘇球`（Shot 1 淋咖啡醬 → Shot 2 淋鮮奶油 → Shot 3 撒可可粉 → Shot 4 湯匙切開 → Shot 5 舀起展示）。
2. **Visual Bible 逐字鎖死（嚴禁同義詞替換）**
   - 寫 `image_prompt` 前，先定義 `visual_bible` 四個字串：`hero_subject`、`surface_and_props`、`lighting_and_tone`、`camera_base`。
   - **每個鏡頭的 `image_prompt` 必須逐字貼上這四段**，只允許修改「本鏡新增的動作/狀態變化」。
   - 禁止在同一支影片裡混用 `light-wood table` / `walnut table` / `wooden tabletop`，或 `cream plate` / `beige stoneware plate` / `white ceramic dish`——同義詞會讓 `nano2` 生成不同場景。
3. **每條視覺規則寫成「可判讀 match / mismatch」的具體句子**
   - ❌ 壞：`warm cozy cafe table`
   - ✅ 好：`warm pale natural oak wood table with straight horizontal grain, centered matte cream ceramic flat plate (no rim pattern), warm morning sunlight entering from the left side window`
4. **靜態圖（`nano2`）管外觀，動態圖（`veo-lite` I2V）只管動作**
   - Google 官方 Veo 3.1 I2V 核心原則：**不要在 `video_prompt` 重複描述主角外觀、背景與光線**，過度重複會干擾模型、引發畫面漂移與重新生成錯誤。
   - `video_prompt` 只寫：**運鏡鎖定 + 單向物理動作 + 速度/重力約束 + 局部環境動態（例如蒸氣、微晃）**。
5. **避開易穿幫的懸空／重複動作**
   - 容易壞掉的動作（打蛋、雙手反覆拿取、手指細微搓揉）**改切結果狀態**或用「畫面外伸入倒液」取代。
   - 優先選 `veo-lite` 最穩的單向連續物理動作：淋醬滑落、絲帶倒糊、細篩撒粉、抽烤盤、刀/匙單向垂直切下。

## 2. 標準 Prompt 公式

### A. 靜態參考圖 `image_prompt`（給 `nano2`）
```text
Vertical 9:16 photo, {camera_base}, {hero_subject} in state: {shot_state}, resting on {surface_and_props}, {lighting_and_tone}, {incoming_prop_if_any}, clean realistic photography, no text, no watermark
```
- 禁用浮誇空泛詞：`hyper-detailed`, `dreamy bokeh`, `cinematic`, `dramatic`, `ultra-realistic 8k`。

### B. 動態影片 `video_prompt`（給 `veo-lite` I2V，只寫動作！）
```text
Locked static camera, zero camera drift, real-time normal speed, natural gravity-driven physics, no slow motion, no time-lapse. {single_direction_motion_verb_and_physical_result}.
```
- 長度保持精簡（1–2 句），聚焦動作起點、方向與物理結果（例如 `glides smoothly down the curved sides with zero pooling`）。

## 3. 標準 `scripts/<ID>.json` 結構（新增 `visual_bible`）

```json
{
  "id": "A3",
  "theme": "鏡面咖啡提拉米蘇球",
  "budget_credits_cap": 50,
  "video_model": "veo-lite",
  "image_model": "nano2",
  "aspect": "9:16",
  "project_id": "f4639920-087b-4859-b3aa-59252838bf63",
  "bgm_path": "assests/森の小さなレストラン [oC2HvHKDjeU] (8s–1m00s).m4a",
  "visual_bible": {
    "hero_subject": "a single smooth round white mascarpone tiramisu dome",
    "surface_and_props": "a matte cream ceramic flat plate (plain unpatterned rim) on a warm pale natural oak wood table with horizontal grain",
    "lighting_and_tone": "warm natural afternoon cafe daylight coming from the left side window with soft rightward shadows",
    "camera_base": "50-degree high angle, centered framing, tripod locked"
  },
  "shots": [
    {
      "index": 1,
      "role": "0-2.5s 鉤子：淋深咖啡鏡面醬",
      "action_zh": "深咖啡可可醬從玻璃壺口傾下，零停留滑過提拉米蘇圓球",
      "image_prompt": "...",
      "video_prompt": "..."
    }
  ]
}
```
