"""Native video/audio passes, continuous original-speed alignment and delivery."""
import json
import bisect
import copy
import math
import shutil
import subprocess
import wave
from pathlib import Path
from .sources import read, write
from .runtime import Controller
from replay_camera.renderer import ReplayAPI, capture
from replay_camera.transport import wire_sequence
from replay_camera.audio import realtime_plan, capture_realtime


def info(path):
    import av
    with av.open(str(path)) as c:
        v = c.streams.video[0]
        return {'width': v.width, 'height': v.height, 'fps': str(v.average_rate), 'codec': v.codec_context.name,
                'color_primaries': int(v.codec_context.color_primaries), 'color_transfer': int(v.codec_context.color_trc),
                'color_matrix': int(v.codec_context.colorspace),
                'duration': float(c.duration/av.time_base), 'audio_streams': len(c.streams.audio), 'bytes': Path(path).stat().st_size}


class SequenceAPI(ReplayAPI):
    def __init__(self, shot, folder):
        super().__init__()
        self.wire, report = wire_sequence(shot)
        write(Path(folder)/'sequence-transport.json', report)
        write(Path(folder)/'wire-sequence.json', self.wire)

    def request(self, resource, body=None):
        if resource == 'sequence' and body:
            body = self.wire
        return super().request(resource, body)


def sampling(path):
    import av
    with av.open(str(path)) as c:
        times = [float(p.pts*p.time_base) for p in c.demux(c.streams.video[0]) if p.pts is not None]
    duration = max(times)-min(times)
    return {'encoded_frames': len(times), 'measured_wall_fps': (len(times)-1)/duration if duration else 0,
            'maximum_wall_frame_gap': max((b-a for a, b in zip(times, times[1:])), default=0),
            'unique_rendered_frames_verified': False}


def trim_preview(plan, start, end):
    plan = copy.deepcopy(plan)
    if len(plan['shots']) != 1:
        raise ValueError('Preview one continuous take')
    s = plan['shots'][0]
    if not s['start'] <= start < end <= s['end']:
        raise ValueError('Preview must lie inside the compiled take')
    def value(track,t):
        i=bisect.bisect_left([k['time'] for k in track],t)
        if i==0:return copy.deepcopy(track[0]['value'])
        if i==len(track):return copy.deepcopy(track[-1]['value'])
        a,b=track[i-1:i+1];u=(t-a['time'])/(b['time']-a['time']);x,y=a['value'],b['value']
        return {k:x[k]+(y[k]-x[k])*u for k in x} if isinstance(x,dict) else x+(y-x)*u
    s.update(id=s['id']+'-preview',start=start,end=end,expected_output_seconds=(end-start)/s['speed'])
    for label,t in [('first_pose',start),('last_pose',end)]:
        s[label]={key:value(s['sequence'][key],t) for key in ['cameraPosition','cameraRotation','fieldOfView']}
    for key,track in s['sequence'].items():
        s['sequence'][key]=[{'time':start,'value':value(track,start),'blend':'linear'},*[k for k in track if start<k['time']<end],{'time':end,'value':value(track,end),'blend':'linear'}]
    plan['preview_only']={'game_interval':[start,end],'complete_play':False}
    return plan


def record(job, plan_path, folder, kind='video', league_root=None):
    job, folder = Path(job), Path(folder)
    p = read(plan_path)
    if len(p['shots']) != 1:
        raise ValueError('Record one continuous play per plan; separately author additional takes')
    controller = Controller(job, league_root)
    if p['match_id'] != controller.mid:
        raise ValueError('Plan belongs to another match')
    folder.mkdir(parents=True, exist_ok=True)
    audio_reset = controller.reset_audio_session() if kind == 'audio' else None
    if audio_reset is not None:
        write(folder/'audio-reset.json', audio_reset)
    with controller.preserve():
        controller.background()
        write(folder/'compiled-plan.json', p)
        if kind == 'audio':
            import imageio_ffmpeg
            p = realtime_plan(p, preroll=5, postroll=3, maximum_time=controller.replay.request('playback')['length']-.15)
            source = capture_realtime(p, folder, controller.preflight, imageio_ffmpeg.get_ffmpeg_exe(), info)
            source['bus'] = 'game-mix'
            source['volume_settings'] = controller.lcu('/lol-game-settings/v1/game-settings')['Volume']
            source['audio_session_reset'] = audio_reset
            write(folder/'audio-source.json', source)
            return {'audio_source': str((folder/'audio-source.json').resolve()), 'game_speed': source['game_speed']}
        speed = p['shots'][0]['speed']
        if speed not in (1, .25):
            raise ValueError('Picture plans support 1x or quarter-speed capture')
        rows = capture(p, folder, controller.preflight, api=SequenceAPI(p['shots'][0], folder), media_probe=info, capture_fps=40)
        row = rows[0]
        evidence = sampling(row['path'])
        evidence['nominal_frames_per_game_second'] = evidence['measured_wall_fps']/speed
        write(folder/'sampling.json', evidence)
        if evidence['measured_wall_fps'] < 30:
            raise RuntimeError('Capture below measured 30 wall fps; retain master, increase native sampling and recapture before delivery')
        contact_sheet(row['path'], folder/'contact.jpg', speed=speed, game_start=row['actual_game_start'])
        return {'capture': str(Path(row['path']).with_suffix('.capture.json').resolve()), 'sampling': evidence, 'contact': str((folder/'contact.jpg').resolve())}


def contact_sheet(path, target, speed=1, game_start=0):
    import av
    from PIL import Image, ImageDraw
    with av.open(str(path)) as c:
        duration = float(c.duration/av.time_base)
    picks = [duration*u for u in (.02, .18, .35, .52, .69, .86, .98)]
    sheet = Image.new('RGB', (1280, 4*386), '#111827')
    draw = ImageDraw.Draw(sheet)
    # One sequential decode avoids expensive repeated VP9 seeks.
    i = 0
    with av.open(str(path)) as c:
        for f in c.decode(video=0):
            t = float(f.pts*f.time_base)
            if i < len(picks) and t >= picks[i]:
                x, y = i%2*640, i//2*386
                sheet.paste(f.to_image().resize((640,360)), (x,y))
                draw.text((x+10,y+366), f'game {game_start+t*speed:.2f}s | output {t:.2f}s', fill='white')
                i += 1
            if i == len(picks):
                break
    sheet.save(target, quality=93)


def align_pcm(source, actual_start, frames):
    """Return unchanged stereo 48kHz 24-bit source samples plus zero padding."""
    if source['game_speed'] != 1:
        raise ValueError('Audio source must be captured at 100% game speed')
    offset = round((actual_start-source['game_start'])*48000)
    if offset < 0:
        raise ValueError('Audio starts after the video; capture adequate preroll')
    with wave.open(str(source['wav']), 'rb') as w:
        if (w.getnchannels(), w.getframerate(), w.getsampwidth()) != (2,48000,3):
            raise ValueError('Expected stereo 48kHz 24-bit WAV source')
        w.setpos(min(offset,w.getnframes()))
        raw = w.readframes(frames)
    count = len(raw)//6
    return raw + bytes((frames-count)*6), {'source_offset_samples': offset, 'copied_samples': count, 'zero_tail_samples': frames-count}


def write_wav(path, raw):
    with wave.open(str(path), 'wb') as w:
        w.setnchannels(2)
        w.setframerate(48000)
        w.setsampwidth(3)
        w.writeframes(raw)


def deliver(job, capture_path, audio_paths, folder, encoder='libx264'):
    import imageio_ffmpeg
    import numpy as np
    folder = Path(folder).resolve()
    if (folder/'clip.mp4').exists():
        raise FileExistsError('Delivery exists; choose a new folder')
    folder.mkdir(parents=True, exist_ok=True)
    cap = read(capture_path)
    if cap.get('match_id') != read(Path(job)/'job.json')['match_id']:
        raise ValueError('Picture source belongs to a different match')
    speed = cap['native_playback_speed']
    if speed not in (1, .25):
        raise ValueError('Expected a native video take at 1x or quarter speed')
    fps = round(30/speed)
    check = sampling(cap['path'])
    if check['measured_wall_fps'] < 30:
        raise ValueError('Insufficient native sampling for normal-speed delivery')
    video = info(cap['path'])
    duration = math.ceil(min(video['duration'], cap['expected_output_seconds_from_hydrated_start'])*speed*fps)/fps
    frames = round(duration*48000)
    sources = [read(p) for p in audio_paths]
    if not sources:
        raise ValueError('Supply at least one separately captured 1x audio source')
    arrays, copies = [], []
    for i, source in enumerate(sources):
        if source.get('capture', {}).get('match_id') != cap['match_id']:
            raise ValueError('Audio source belongs to a different match')
        raw, copied = align_pcm(source, cap['actual_game_start'], frames)
        write_wav(folder/f'original-{i+1}.wav', raw)
        b = np.frombuffer(raw, np.uint8).reshape(-1,3)
        q = b[:,0].astype(np.int32) | b[:,1].astype(np.int32)<<8 | b[:,2].astype(np.int32)<<16
        arrays.append((((q^0x800000)-0x800000)/8388608).reshape(-1,2))
        copies.append(copied)
    mix = sum(arrays)
    gain = min(4, .95/max(float(np.abs(mix).max()),1e-9))
    def encode(x):
        q = np.round(np.clip(x,-1,1-1/8388608)*8388608).astype(np.int32).reshape(-1)
        return np.stack([q&255,(q>>8)&255,(q>>16)&255],axis=1).astype(np.uint8).tobytes()
    write_wav(folder/'mix.wav', encode(mix*gain))
    for i, x in enumerate(arrays):
        write_wav(folder/f'track-{i+1}.wav', encode(x*gain))
    ff = imageio_ffmpeg.get_ffmpeg_exe()
    args = [ff,'-hide_banner','-loglevel','error','-y','-i',cap['path'],'-i',str(folder/'mix.wav')]
    for i in range(len(arrays)):
        args += ['-i',str(folder/f'original-{i+1}.wav')]
    args += ['-filter_complex',f'[0:v]setpts=(PTS-STARTPTS)*{speed},fps={fps},tpad=stop_mode=clone:stop_duration=1,trim=duration={duration}[v]', '-map','[v]','-map','1:a:0']
    for i in range(len(arrays)):
        args += ['-map',f'{i+2}:a:0']
    args += ['-c:v',encoder]
    args += ['-preset','p5','-cq','18','-b:v','0'] if encoder == 'h264_nvenc' else ['-preset','fast','-crf','18']
    args += ['-pix_fmt','yuv420p','-r',str(fps),'-fps_mode','cfr','-c:a','aac','-b:a','192k','-color_primaries','bt709','-color_trc','bt709','-colorspace','bt709','-t',str(duration),'-movflags','+faststart']
    # NVENC may leave primaries/transfer unspecified in H.264 VUI even when
    # container color flags were requested. Tag the verified SDR bitstream too.
    args += ['-bsf:v','h264_metadata=colour_primaries=1:transfer_characteristics=1:matrix_coefficients=1:video_full_range_flag=0']
    for i, title in enumerate(['Game mix',*[s.get('bus',f'Original stem {i+1}') for i,s in enumerate(sources)]]):
        args += [f'-metadata:s:a:{i}','handler_name='+title,f'-disposition:a:{i}','default' if i == 0 else '0']
    args += [str(folder/'clip.mp4')]
    subprocess.run(args, check=True)
    facts = info(folder/'clip.mp4')
    if (facts['width'],facts['height'],facts['fps']) != (video['width'],video['height'],f'{fps}/1'):
        raise RuntimeError('Delivery dimensions/frame rate failed validation')
    if [facts[k] for k in ['color_primaries','color_transfer','color_matrix']] != [1,1,1]:
        raise RuntimeError('SDR BT.709 bitstream tags failed validation')
    report = {'match_id': read(Path(job)/'job.json')['match_id'], 'delivery': facts, 'video_capture': str(Path(capture_path).resolve()),
              'video_speedup': 1/speed, 'output_game_speed': 1, 'audio_time_stretch': False, 'mix_gain': gain,
              'audio_sources': sources, 'sample_copies': copies, 'sampling': check,
              'pixel_review_required': True, 'note': f'{fps}fps CFR; no optical flow. Sampling does not prove every frame is visually unique.'}
    write(folder/'delivery.json', report)
    contact_sheet(folder/'clip.mp4',folder/'contact.jpg',game_start=cap['actual_game_start'])
    gallery(folder, sources, facts)
    return report


def gallery(folder, sources, facts):
    import html
    assets = Path(__file__).resolve().parents[2]/'assets'
    for name in ['replay-mixer.js','replay-mixer.css']:
        shutil.copy2(assets/name,folder/name)
    tracks = ''.join(f'<div class="track" data-track="{i}" data-audible="true"><span class="track-name">{html.escape(s.get("bus", "Game audio"))}</span><button data-mute aria-pressed="false">Mute</button><button data-solo aria-pressed="false">Solo</button><input data-volume type="range" min="0" max="100" value="100"><output>100%</output><audio data-label="{html.escape(s.get("bus", "Game audio"), quote=True)}" preload="none" src="track-{i+1}.wav"></audio></div>' for i,s in enumerate(sources))
    page = f'''<!doctype html><html lang="en"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>League clip review</title><link rel="stylesheet" href="replay-mixer.css"><script defer src="replay-mixer.js"></script><main><h1>League clip review</h1><p>1440p Â· 120fps Â· 100% game speed Â· independently muted original-speed audio.</p><article data-replay="clip"><div class="player"><video muted playsinline preload="metadata" src="clip.mp4"></video><div class="transport"><button data-play>Play</button><button data-restart>Restart</button><input data-seek type="range" min="0" max="{facts['duration']}" step="0.01" value="0"><span data-time></span><button data-fullscreen>Fullscreen</button></div><div class="mixer"><span data-status></span>{tracks}<div class="master"><label>Master<input data-master type="range" min="0" max="100" value="100"></label><output data-master-value>100%</output><button data-master-mute aria-pressed="false">Mute all</button></div></div></div><p><a href="clip.mp4">MP4</a> Â· <a href="delivery.json">Timing and capture evidence</a> Â· <a href="contact.jpg">Review frames</a></p></article></main></html>'''
    (folder/'index.html').write_text(page,encoding='utf-8')
