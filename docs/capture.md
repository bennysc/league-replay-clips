# Capture walkthrough

Start with a downloaded replay and the `$job` from the README. Replace the example moment and times below with an entry from `$job/moments.json`.

```powershell
$moment = 'play-123456'
python scripts/league_clips.py load --job $job
python scripts/league_clips.py sample --job $job --start 110 --end 130
python scripts/league_clips.py plan --job $job --moment $moment --mode gameplay --out "$job/story.json"
python scripts/league_clips.py compile --job $job --story "$job/story.json" --out "$job/plan.json"
python scripts/league_clips.py preview --job $job --plan "$job/plan.json" --start 120 --end 126 --out "$job/preview"
```

Pad the sampling range by a second on either side of the entire play, while staying inside the match. Use the selected play's actual timestamps for the preview. If a play starts at 0, the first playable moment must be after the first hydrated position sample. Inspect the preview WebM and `contact.jpg`. Use `--mode cinematic` for a tracking camera, or set an explicit `--hero` participant ID. Consult [framing](framing.md), [motion curves](motion-curves.md), and the [camera schema](story.schema.json) to adjust a story. Crowded or widely separated fights can fail framing validation. Adjust the angle, bounds or selected participants and preview the change.

```powershell
python scripts/league_clips.py record --job $job --plan "$job/plan.json" --out "$job/picture"
python scripts/league_clips.py record --job $job --plan "$job/plan.json" --kind audio --out "$job/audio"
$take = Get-ChildItem "$job/picture/*.capture.json" | Select-Object -First 1
python scripts/league_clips.py export --job $job --capture $take.FullName --audio "$job/audio/audio-source.json" --out "$job/delivery"
```

Open the delivery `index.html` and check the pictures and sound. The master MP4 contains a game mix plus the original captured audio. Separate game categories require separate recordings. Use `--encoder h264_nvenc` on a compatible Nvidia setup if desired. By default export uses CPU encoding.

If `load` cannot reach the Replay API, check the client is signed in and idle, the ROFL matches the installed build, and the replay API setting survived launch. Run `doctor --job` to see viewport and graphics settings. Keep the replay window open and unminimized. Use `python scripts/league_clips.py COMMAND --help` for command options.
