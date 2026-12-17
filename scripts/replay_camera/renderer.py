"""Optional mutating Replay API adapter. Import and compile are always offline.

The caller owns the replay process, graphics settings and background window.
This module never loads/closes a replay, edits client settings, or activates UI.
Only call capture after acquiring exclusive ownership of the replay session.
"""
import json
import ssl
import time
import urllib.request
from pathlib import Path
from .compiler import CompileError

SUPPORTED_SIZES = {(1920, 1080), (2560, 1440)}


class ReplayAPI:
    BASE='https://127.0.0.1:2999'
    def __init__(self, timeout=5):
        self.timeout=timeout
        # Self-signed TLS exception is confined to the fixed loopback origin.
        self.context=ssl._create_unverified_context()

    def request(self, resource, body=None):
        if resource not in ['game','render','playback','sequence','recording']:
            raise ValueError('Unsupported resource')
        req=urllib.request.Request(self.BASE+'/replay/'+resource,
            data=None if body is None else json.dumps(body).encode(),
            headers={'Content-Type':'application/json'})
        with urllib.request.urlopen(req,context=self.context,timeout=self.timeout) as response:
            return json.load(response)

    def inspect(self):
        """Read-only snapshot, safe to call without altering the camera."""
        return {name:self.request(name) for name in ['game','render','playback','recording','sequence']}

    def seek_and_hydrate(self,t):
        self.request('playback',{'paused':True,'time':t})
        deadline=time.monotonic()+20
        while True:
            p=self.request('playback')
            if not p['seeking'] and abs(p['time']-t)<.08:break
            if time.monotonic()>deadline:raise TimeoutError('Replay seek did not complete')
            time.sleep(.05)
        # Paused seek returns the new time before actor transforms refresh.
        self.request('playback',{'paused':False,'speed':.1})
        time.sleep(.12)
        self.request('playback',{'paused':True})
        actual=self.request('playback')['time']
        if not t<=actual<=t+.15:raise RuntimeError('Unexpected hydration time advance')
        return actual


def wait_for_recording_start(api, initial, trace, timeout=5, clock=time.monotonic, sleep=time.sleep):
    """Observe native start while playback is still paused; never infer it from POST success."""
    deadline=clock()+timeout;state=initial
    while True:
        trace.append({'phase':'start','state':state})
        if state.get('recording'):
            if (state.get('width'),state.get('height')) not in SUPPORTED_SIZES:
                raise RuntimeError('Native recorder acknowledged an invalid render surface')
            return state
        if clock()>=deadline:raise TimeoutError('Native recorder did not acknowledge recording start')
        sleep(.05);state=api.request('recording')


def wait_for_media(path, probe=None, timeout=15, settle_seconds=.5, clock=time.monotonic, sleep=time.sleep):
    """Native recording=false can precede asynchronous file creation/finalization."""
    deadline=clock()+timeout;previous=None;stable_since=None;last_error=None
    while clock()<deadline:
        try:
            stat=path.stat();signature=(stat.st_size,stat.st_mtime_ns)
            if stat.st_size>0:
                if signature!=previous:stable_since=clock();previous=signature
                elif stable_since is not None and clock()-stable_since>=settle_seconds:
                    metadata=probe(path) if probe else None
                    return {'bytes':stat.st_size,'media_probe':metadata,'file_stable_seconds':clock()-stable_since}
        except (OSError,ValueError,RuntimeError) as error:last_error=str(error)
        sleep(.1)
    raise TimeoutError('Native media did not become nonempty/stable/readable: '+str(path)+(' ('+last_error+')' if last_error else ''))


def validate_shot_speed(shot):
    speed=shot.get('speed',1);track=shot['sequence'].get('playbackSpeed',[])
    if speed<=0 or not track or any(abs(k['value']-speed)>1e-6 for k in track):
        raise ValueError('Shot speed and every playbackSpeed keyframe must agree; recompile after changing speed')


def capture(compiled, output_dir, preflight, api=None, shot_ids=None, media_probe=None, capture_fps=60, extra_wall_seconds=0):
    """Record separately compiled takes; use assemble() for literal hard cuts.

    preflight is a callable returning runtime evidence for every shot, with
    match_id, process_id, replay_only, borderless_background, width, height,
    sdr_hdr_off, player_names_setting. A caller's hook
    must inspect the actual renderer/client, not simply echo requested values.
    This adapter cannot itself establish those UI/graphics facts.
    """
    if isinstance(capture_fps,bool) or not isinstance(capture_fps,int) or not 1<=capture_fps<=240:
        raise ValueError('capture_fps must be an integer from 1 to 240')
    if extra_wall_seconds<0:raise ValueError('extra_wall_seconds must be nonnegative')
    api=api or ReplayAPI();root=Path(output_dir).resolve();root.mkdir(parents=True,exist_ok=True)
    manifest=[]
    for shot in compiled['shots']:
        if shot_ids and shot['id'] not in shot_ids:continue
        validate_shot_speed(shot)
        checks=preflight()
        required_checks=['replay_only','borderless_background','sdr_hdr_off']
        for key in required_checks:
            if checks.get(key) is not True:raise RuntimeError('Capture preflight failed: '+key)
        if checks.get('match_id')!=compiled['match_id']:raise RuntimeError('Wrong replay loaded')
        size = (checks.get('width'), checks.get('height'))
        if size not in SUPPORTED_SIZES:
            raise RuntimeError('Set the replay window to 1920x1080 or 2560x1440')
        if checks.get('process_id')!=api.request('game')['processID']:raise RuntimeError('Replay process changed')
        if api.request('recording')['recording']:raise RuntimeError('Another recording owns this renderer')
        target=root/(shot['id']+'.webm')
        if target.parent!=root:raise ValueError('Shot ID must be a single safe filename')
        if target.exists():raise FileExistsError(target)
        trace=[]
        api.request('sequence',{})
        actual_start=api.seek_and_hydrate(shot['start'])
        if actual_start>=shot['end']:raise RuntimeError('Hydration advanced past the end of this shot')
        api.request('render',{**shot['render'],**shot['first_pose']})
        api.request('sequence',shot['sequence'])
        api.request('playback',{'speed':shot['speed'],'paused':True})
        # Before recording, width/height may describe a previous failed take.
        # Trust the freshly inspected preflight surface, then check active output below.
        started=False
        try:
            state=api.request('recording',{'recording':True,'path':str(target),'codec':'webm','startTime':-1,
                'endTime':shot['end'],'framesPerSecond':capture_fps,'enforceFrameRate':False,'lossless':False})
            started=True
            state=wait_for_recording_start(api,state,trace)
            api.request('playback',{'paused':False})
            expected=(shot['end']-actual_start)/shot['speed']
            expected_media=expected+extra_wall_seconds
            deadline=time.monotonic()+expected_media*3+30
            while True:
                state=api.request('recording')
                trace.append({'phase':'recording','state':state})
                if (state['width'],state['height'])!=size:raise RuntimeError('Render surface changed during capture')
                if not state['recording']:break
                if time.monotonic()>deadline:raise TimeoutError('Native recording timed out')
                time.sleep(.1)
        except BaseException as error:
            target.with_suffix('.capture.failure.json').write_text(json.dumps({'shot_id':shot['id'],
                'error':str(error),'actual_game_start':actual_start,'trace':trace},indent=2),encoding='utf-8')
            raise
        finally:
            api.request('playback',{'paused':True})
            if started and api.request('recording')['recording']:api.request('recording',{'recording':False})
        final_playback=api.request('playback')
        try:
            if final_playback['time']<shot['end']-.05:
                raise RuntimeError('Native recording stopped before reaching the requested end')
            media=wait_for_media(target,probe=media_probe)
            if media['media_probe']:
                observed=media['media_probe']
                if (observed.get('width'),observed.get('height'))!=size:raise RuntimeError('Recorded file has incorrect dimensions')
                if 'duration' in observed and abs(observed['duration']-expected_media)>max(.2,expected_media*.1):
                    raise RuntimeError('Recorded file duration differs from hydrated game interval / playback speed')
        except BaseException as error:
            target.with_suffix('.capture.failure.json').write_text(json.dumps({'shot_id':shot['id'],
                'error':str(error),'actual_game_start':actual_start,'final_playback':final_playback,'trace':trace},indent=2),encoding='utf-8')
            raise
        row={'match_id':compiled['match_id'],'shot_id':shot['id'],'path':str(target),'actual_game_start':actual_start,
             'native_playback_speed':shot['speed'],'requested_wall_fps':capture_fps,
             'nominal_frames_per_game_second':capture_fps/shot['speed'],
             'sampling_note':'Requested native wall-clock sampling, not a certificate of unique source frames.',
             'labels':shot.get('labels','native'),
             'requested_game_start':shot['start'],'requested_game_end':shot['end'],
             'observed_game_end':final_playback['time'],'expected_output_seconds_from_hydrated_start':expected,
             'extra_wall_seconds':extra_wall_seconds,'expected_capture_wall_seconds':expected_media,
             'runtime_preflight':checks,'native_recording':state,'media':media,'trace':trace,
             'pixel_review_required':True}
        target.with_suffix('.capture.json').write_text(json.dumps(row,indent=2),encoding='utf-8')
        manifest.append(row)
    (root/'capture-manifest.json').write_text(json.dumps(manifest,indent=2),encoding='utf-8')
    return manifest


def assemble(paths, output, ffmpeg, fps=60):
    """CPU reference export adapter: normalize each take, then hard-cut concat.

    Requires an existing FFmpeg executable. CFR may duplicate native gaps; it
    does not create 60 unique frames. BT.709 tagging does not convert HDR to SDR:
    capture SDR at source. Native resolution must be 1920x1080 or 2560x1440.
    The parent capture pipeline can supply its verified NVENC packaging instead.
    """
    import subprocess
    import tempfile
    output=Path(output).resolve()
    if output.exists():raise FileExistsError(output)
    output.parent.mkdir(parents=True,exist_ok=True)
    with tempfile.TemporaryDirectory(prefix='replay-camera-',dir=output.parent) as tmp:
        tmp=Path(tmp);normalized=[]
        for index,path in enumerate(paths):
            dest=tmp/f'{index:03}.mp4'
            subprocess.run([str(ffmpeg),'-hide_banner','-loglevel','error','-n','-i',str(Path(path).resolve()),
                '-map','0:v:0','-map','0:a:0?','-vf',f'fps={fps},format=yuv420p',
                '-c:v','libx264','-crf','18','-preset','medium','-c:a','aac','-b:a','192k',
                '-color_primaries','bt709','-color_trc','bt709','-colorspace','bt709',str(dest)],check=True)
            normalized.append(dest)
        if not normalized:raise ValueError('No takes')
        # Generated filenames contain no quoting-sensitive characters.
        listing=tmp/'takes.txt';listing.write_text('\n'.join("file '"+p.name+"'" for p in normalized),encoding='utf-8')
        subprocess.run([str(ffmpeg),'-hide_banner','-loglevel','error','-n','-f','concat','-safe','1',
            '-i',str(listing),'-c','copy','-movflags','+faststart',str(output)],check=True)
    return str(output)
