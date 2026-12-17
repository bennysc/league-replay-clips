# League Replay Clips

Download your League of Legends replays, find fights and multi-kills, and turn them into gameplay clips, cinematic shots, or highlight reels. The default workflow uses the local League client with no API key. An optional Riot Match-V5 mode supplies match and timeline data.

**Using an agent?** Give it this repository and tell it which match or moment to work on. The [agent instructions](AGENTS.md) walk it through the job. For capture, run the agent on the Windows PC where League is installed.

## Download a replay

Install Python 3.11 or newer, open League, and sign in. From the cloned repository, run the following in PowerShell.

```powershell
python scripts/league_clips.py recent --count 10
$match = 'NA1_1234567890' # Replace with a match ID from the list
python scripts/league_clips.py download $match
```

The download command prints the verified ROFL path. League normally stores it under `Documents/League of Legends/Replays`. You can also download a replay using League's match history. The client must still offer the replay, and its build must match your installed game. Set `LEAGUE_ROOT` to your install folder if League lives outside `C:/Riot Games/League of Legends`.

## Make a clip

This workflow supports completed ten-player Summoner's Rift matches.

```powershell
python -m pip install -r requirements.txt
$job = "jobs/$match"
python scripts/league_clips.py ingest $match --job $job
python scripts/league_clips.py moments --job $job
```

The moment list contains IDs and suggested boundaries in game seconds. It ranks local kill clusters and flags nearby objectives. For match timelines unavailable locally, set `RIOT_API_KEY` privately in your environment and add `--source riot` to `ingest`. Downloads still use your signed-in League client. [Riot API documentation](https://developer.riotgames.com/apis#match-v5)

Before capture, add `EnableReplayApi=1` under `[General]` in League's `Config/game.cfg`. Set League to borderless windowed at 1920×1080 or 2560×1440 on an SDR display. For player names, choose summoner names above health bars in the interface settings. Read the [capture walkthrough](docs/capture.md) for a complete example from camera planning through MP4 export.

Use `--mode gameplay` for the familiar overhead angle and in-game HUD, or `--mode cinematic` for an editable free-camera plan. Default capture is 1× speed with 30 fps delivery. `plan --speed 0.25` records the picture more slowly for a 120 fps export at normal playback speed. Both modes record a separate 1× game mix.

## Make a reel

```powershell
python scripts/league_clips.py reel jobs/first/delivery/clip.mp4 jobs/second/delivery/clip.mp4 --out outputs/highlights.mp4
python scripts/league_clips.py reel --project my-reel.json --out outputs/edited-highlights.mp4
```

The first command joins clips in order. The second uses the portable Week 4 editor stages for cards, speed ramps, local music and SFX cues, reusable video segments, and a documented mix. See the [reel project format](docs/reels.md).

League Replay Clips is not endorsed by Riot Games and does not reflect the views or opinions of Riot Games or anyone officially involved in producing or managing Riot Games properties. Riot Games and all associated properties are trademarks or registered trademarks of Riot Games, Inc. [Riot developer policies and Replay API](https://developer.riotgames.com/docs/lol)
