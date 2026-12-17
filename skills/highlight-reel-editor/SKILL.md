---
name: highlight-reel-editor
description: Use when making a game or sports highlight reel from recorded clips: structure, beat-synced music, subtle effects, slow motion, sound design, mix, QA.
---

# Highlight reel editor

Build a finished highlight film (one MP4 plus editable timeline, stems and QA evidence) from reviewed gameplay clips, with music cut to the action, subtle graphics, smooth slow motion and a clean broadcast-level mix.

The film is a timeline you can regenerate: a JSON list of segments (cards, stings, plays, title, end card, credits), music cues and an SFX cue sheet. Pictures and audio are rendered from it. Change the timeline, re-render only what changed.

## 1. Gather and verify the material first

- **Clips:** use only reviewed captures. For each clip record the source path, its frame rate, the game time of its first frame, the play window and the audio file.
- **Facts:** every on-screen number (kills, gold, score, series result, multi-kill label, date, next fixture) comes from a source you can cite (stats API, timeline events, schedule sheet). Never invent a value; if one is missing, leave it off the card.
- **Multi-kills:** compute from timeline events (same player, kills within 10 s, 30 s before the fifth), then confirm the big ones (penta, quadra) by looking at the in-game banner in a frame. Banners can lag behind the kill because announcements queue.
- **Player art:** use the exact skin a player wore when it's known from replay data. If it isn't, use the champion's default splash only when the user agrees, and say so in the README. Never guess a skin.
- **Display names:** convert internal keys to display names (MonkeyKing → Wukong, Kaisa → Kai'Sa).

## 2. Structure

Default film: cold open → title → awards countdown (05 → 01) → series, each with all its clips together, both teams, in game order → next-week end card → credits.

- **No repeated clips:** a play used for an award is left out of its series.
- **Awards:** pick from computed metrics, at most two per series. Most Impactful is the largest win-model swing. Best Turnaround is the biggest swing while behind on gold. Best Teamfight is an even pre-fight state with at least two deaths per side. Bloodiest Fight is the most deaths in the shortest span. Best Multi-kill is the highest tier. Save the basis as JSON.
- **Card (about 4.5 s):** player art fullscreen, a big numeral (award number or G1/G2/G3), the player name and role · champion, and a short data strip (game clock, kills, gold, this fight's score).
- **Lower third:** compact, minimal, champion icon, on for about 5 s.
- **Clean style:** standard game HUD view; no rings, callouts or score bug. Cover client overlays such as an FPS or ping counter with a small branded corner plate.
- **All-plays variant:** every clip in series order, with no awards section.
- **When asked to drop the intro text,** the cold open is just beat-cut shots with no words.

## 3. Music: synchronized and flowing

- **Source:** use only cleared music (for League: the Riot Creator-Safe playlist). Ask before using label-owned songs, since they get Content ID claims.
- **No repeats:** don't reuse tracks from earlier weeks; keep a used-track list across films.
- **Variety:** mix anthems, orchestral, electronic and pop. Avoid a run of one genre, such as all metal.
- **Analyze every candidate:** tempo, beat and downbeat times, per-bar energy and the arrivals (bar lines where the music gets clearly bigger). Compute key clarity (chroma vs key profiles) and skip clashing tracks (below about 0.6). Require each track to be at least as long as the set it covers.
- **Cue planning:** one song per set (the intro or awards block, then each series). The track's strongest arrival lands on the set's first decisive kill.
  - Beat-lock the cue start by flexing the preceding card by up to ±30 frames.
  - Beat-lock every later item start by trimming the previous play's quiet tail (at most about 0.55 s, never within 1 s of the last kill).
  - Put card numeral hits on the strongest beat 0.55–1.05 s into the card, and bumper or title hits on a beat as well.
- **When to change track:** only at a set boundary, or if the track would run out mid-item (then cut at the item boundary). Crossfade cues over the transition (about 0.3 s); only the very end of the film fades out.

## 4. Levels: steady, not pumping

Users find dips and swells jarring. Default to one steady music level under gameplay, a subtle +1.5 dB lift between clips (cards, stings, bumpers) with about 0.8 s ramps, and nothing else. Don't use ducking, kill builds, filter sweeps or set-piece gaps unless asked.

- **Game audio:** de-hum the ambience; normalize each clip to about −26 LUFS; apply gentle compression; fade in over 0.2 s and out across the transition.
- **Music:** normalize each cue's whole excerpt (not just its first seconds).
- **Master:** glue compression (RMS 2:1 above −16 dBFS) → −14 LUFS integrated → 4x-oversampled true-peak limit at −1 dBTP. Then re-limit until the decoded AAC also measures −1 dBTP or lower.

## 5. Slow motion

- **When:** award plays and Triple, Quadra and Penta kills only.
- **Speed ramp:** 1.0x → 0.5x (smoothstep over 0.45 s) from 1.0 s before the decisive kill, hold to 0.75 s after it, then ramp back by 1.15 s.
- **Low-fps sources:** at 30 fps or below, generate in-between frames for the slow window only (ffmpeg `minterpolate=fps=60:mi_mode=mci:mc_mode=aobmc:me_mode=bidir:vsbmc=1`) and splice them frame by frame. Verify that interpolated frame 0 matches the original frame.
- **Sound:** keep slow motion quiet. Use no whooshes, a soft impact on the kill (about −15 dB), slowed game audio up to 14 dB down with a gentle low-pass, and no reverb.

## 6. Transitions and effects: subtle

- **Transitions:** prefer hard cuts or very short motivated transitions. Glitch transitions read as busy; drop them if the user objects. Keep transition frame counts constant so already-rendered gameplay stays reusable.
- **Effects:** a light grade (slight contrast, unsharp mask, split tone), a short logo sting between sections, a slow push-in on cards, and type that animates in on the beat.
- **Sound effects:** sparse and low. An impact on each card numeral, a soft tick as the subtitle types on, a quiet swipe as the lower third enters and leaves, and a riser into the title. Give each a cue sheet entry with its frame and gain.

## 7. Rendering

- **Chunked and resumable:** render in chunks of about 300 frames, content-addressed by a hash of each chunk's inputs, so re-runs skip finished work.
- **Reuse gameplay:** hash play bodies independently of the preceding card, so gameplay can render before card art exists and survives card or music edits. Only the short lead-in chunk depends on its neighbour.
- **Encoding:** x264 veryfast at CRF 16, 60 fps, at the source resolution.
- **Parallelism:** shard the work across processes by chunk name. Finish by concatenating with stream copy and muxing the AAC 320 kb/s master.
- **Long jobs:** split work into calls that fit the time limit, and keep scratch on fast local disk. Copy large outputs into the user's folder with a resumable, hash-verified copier.

## 8. QA before delivery

- **Frames:** the frame count equals the timeline's; audio and video durations match.
- **Visual checks:** a contact sheet of the whole film; frame checks of a card, a lower third and a slow-motion window; the multi-kill banners.
- **Audio:** a loudness plot per stem and segment; −14 LUFS and true peak at or below −1 dBTP after AAC.
- **Preview:** send a 720p preview of the first few minutes before or with the full file.

## 9. Deliverables

- **Files:** the film MP4 (versioned, never overwriting earlier versions); the timeline JSON; the dataset and award basis; stems (game, music and SFX as FLAC, plus master.wav); and the mix report.
- **README:** structure, awards, music table with times and reasons, known gaps such as missing clips or default art, and YouTube chapters (first at 0:00, each at least 10 s apart).
- **CREDITS:** stats source, footage (game publisher), art, each music track with the times it's used, fonts, and the publisher's fan-content disclaimer.
- **Publishing:** don't publish or upload without explicit confirmation. Fill in the title, description (chapters) and visibility to match the channel's earlier uploads, and let the user press Publish.