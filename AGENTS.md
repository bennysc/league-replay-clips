# Agent instructions

Use this repository on the user's Windows PC for League download and capture. Editing an existing MP4 reel works offline. Start with the README and run the CLI help. Ask for a match ID only when you cannot identify the requested game from the signed-in account's recent history or the user's files.

1. Identify the completed match by Riot match ID, and check the replay's roster and build. Run [the download workflow](README.md#download-a-replay) and retain the ROFL path and verification receipt.
2. Ingest the Riot timeline and run `moments`. Select distinct local fights, multi-kills or objective contests that fit the request. Treat clustering as a shortlist. Verify the actual fight and any announced multi-kill in the replay. Use timestamps in game seconds.
3. Load the replay only while League is idle. Sample both sides of the chosen window. Plan and compile the requested camera mode, then inspect a native preview. For gameplay use the in-game HUD and show the local participants. For cinematic footage, check subject identity, framing and visibility through the impact and aftermath. Adjust the story, camera or candidate when the geometry check fails. [Capture walkthrough](docs/capture.md)
4. Record picture and 1× audio, export, and review the opening, critical abilities, deaths, ending and A/V sync. Keep source files, timing receipts and the review page in the job folder. Choose new output folders for revisions.
5. For a single cut of approved clips, use `reel` with MP4 paths. For a produced film, apply [the highlight-reel-editor skill](skills/highlight-reel-editor/SKILL.md) and use the [reel project format](docs/reels.md). Keep the timeline, music and SFX cues, stems, credits and mix report with the film. Get the user's approval before uploading the finished video.

Keep Riot API keys and League lockfile credentials private. Use the user's normal local League session and run one live replay command at a time. Keep locally fetched match data and footage out of Git.
