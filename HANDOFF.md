# ai-slop Handoff (Compact v4.0)

## Paths & Execution (Windows Host)
- Bridge workspace: `C:\Codes\Python\llm-local-bridge\workspace`
- Repo: `ai-slop` (`C00p1r/ai-slop`, `main`) | gflow fork: `gflow-cli` (`develop`, `UiSelectorDriftError` overlay retry + `GFLOW_CLI_DIRECT_READ_TIMEOUT=300` + post-accept retries)
- Host binaries (via `run_host_tool`, never Docker `execute_command`): `gflow`, `youtube-uploader` (`--profile main`, private by default, always `--made-for-kids false --synthetic-media true`), `ffmpeg`, `ffprobe`
- Fixed Flow Project ID: `f4639920-087b-4859-b3aa-59252838bf63`
- Pure BGM: `assests\森の小さなレストラン [oC2HvHKDjeU] (8s–1m00s).m4a` (check Content ID in YouTube Studio before public)

## Active Rules (v4.0 — post-A2_v2 retrospective)
- **Camera & Look**: Natural ~55–65° high chef POV (dark apron / forearms / gloves at top edge), scratched brushed stainless steel bowl on stainless prep table, cool bright neutral fluorescent light. Avoid banned AI-slop words (`warm tungsten`, `soft rim light`, `dreamy bokeh`, `hyper-detailed`, `cinematic`, `dramatic`).
- **Action Physics**: Use **single-direction continuous actions only** (pour, batter ribbon drip, loaf tin fill, oven pull, intact loaf slice). **Avoid** suspended repeating actions like egg cracking over a full bowl (`veo-lite` hallucinates extra yolks).
- **Speed Prompt**: Always include `locked static camera, zero camera drift, real-time normal speed, natural gravity-driven physics, no slow motion, no time-lapse`.
- **Audio**: **Drop native `veo-lite` ASMR completely** (physically wrong foley + noise-floor jumps). Use fixed pure BGM normalized to `-14 LUFS`, `0.15s` fade-in, `1.2s` fade-out.
- **Ending Pacing**: Hard cuts throughout; slow final reveal segment to `~0.7×` (`setpts=1.4*(PTS-STARTPTS)`) + `0.5s` video fade-out to avoid `suddenly ended`.

## Pipeline (1-Pass Workflow)
1. **Free Refs**: `gflow image t2i --aspect 9:16 --model nano2 --project <ID>` → build 3×2 `frames_grid.jpg` → inspect before spending credits.
2. **Generate Videos**: `gflow video i2v --aspect 9:16 --model veo-lite --max-credits 15 --project <ID>`. Note: MCP HTTP call may return `DEADLINE_EXCEEDED` while host continues — **poll `gflow data list videos`**, never resend billed submits.
3. **Mandatory Usability QA**: Generate `4×4` (`fps=2`, 0.5s/tile, no `drawtext` since Fontconfig is missing) `*_timeline.jpg` for every clip **before** stitching; drop/re-cut any hallucinated segments.
4. **Stitch & Upload**: Hard-cut per-shot `trim_start_sec`/`trim_sec` + fixed BGM + `0.7×` reveal fade → `youtube-uploader upload ... --profile main --privacy private --made-for-kids false --synthetic-media true --json`.

## Current State (2026-12-19)
- `A1`: Retired miniature kitchen test (30 credits).
- `A2`: Partial 90° flat-lay test (`1..3.mp4`, 30 credits).
- `A2_v2` (`黑芝麻抹茶熔岩方磚`): **Uploaded private** (`https://youtu.be/i5FPdvQXtE0`, `video_id: i5FPdvQXtE0`). 7 clean shots (`1, 2, 3, 5, 5b, 5c, 6` — dropped shot 4), `17.50s`, pure BGM, 90 credits.
