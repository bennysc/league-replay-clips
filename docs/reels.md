# Edit a highlight reel

The portable editor uses the timeline, render and mixing ideas from the Week 4 production scripts. It accepts your own approved MP4s, verified captions, artwork and cleared audio as local files.

Copy this JSON to `my-reel.json` and replace the paths and example values. Relative paths resolve next to the project file.

```json
{
  "title": "League Highlights",
  "clips": [
    {
      "path": "clips/river.mp4",
      "title": "River fight",
      "subtitle": "Game 2 · 21:43",
      "card_seconds": 2,
      "start": 0,
      "end": 18,
      "slow_at": 12
    },
    {"path": "clips/base.mp4"}
  ],
  "music": [
    {
      "path": "audio/cleared-track.wav",
      "source_start": 30,
      "seconds": 24,
      "sync": {"clip": 1, "clip_time": 12, "audio_time": 39},
      "gain_db": -22
    }
  ],
  "sfx": [
    {"path": "audio/impact.wav", "at": 0.8, "seconds": 0.4, "gain_db": -18}
  ],
  "credits": ["Game footage: League of Legends replays by Riot Games", "Music: replace with the track and artist"]
}
```

Only the `clips` list and each `path` are required. Add `art` to a clip with a title to put a local image behind its card. `start`, `end` and `slow_at` use seconds within the exported clip. `at` uses seconds in the finished reel. Alternatively specify `sync` so a particular source-audio beat lands on a clip event even when the clip has been slowed. Count clips from 1 in project order. Enter the music arrival time from your own beat analysis or listening review.

```powershell
python scripts/league_clips.py reel --project my-reel.json --out outputs/highlights-v1.mp4
```

The reel is 1080p60. The adjacent project folder includes the compiled timeline, three FLAC stems, a WAV master, credits and a decoded AAC loudness and true-peak report. Rendered segments are cached by content in `.reel-cache` next to the MP4. Use a new MP4 name for revisions. The master targets −14 LUFS and the mux is checked at or below −1 dBTP. Actual loudness depends on the material.

The [editorial skill](../skills/highlight-reel-editor/SKILL.md) also covers awards, source checks, music selection, cadence, interpolation and QA. Those are agent or editor tasks in this version. The CLI uses the supplied order and cues, and its ramps reuse source frames. Use higher-frame-rate source clips when smooth slow motion matters. The simple MP4 join command exports 1080p30 without project stages.
