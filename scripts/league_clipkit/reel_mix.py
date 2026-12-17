"""Week 4's game, music and SFX buses, with a measured AAC master."""
import json
import re
import subprocess

from .reel_timeline import FPS, speed_map

RATE = 48000
SAMPLES_PER_FRAME = RATE // FPS


def audio_samples(ffmpeg, path, start, duration):
    import numpy as np

    raw = subprocess.check_output([*ffmpeg, '-ss', str(start), '-i', str(path), '-t', str(duration),
                                  '-map', '0:a:0', '-ac', '2', '-ar', str(RATE), '-f', 'f32le', 'pipe:1'])
    return np.frombuffer(raw, dtype='<f4').reshape(-1, 2)


def measure(ffmpeg, path):
    result = subprocess.run([ffmpeg[0], '-hide_banner', '-nostats', '-i', str(path), '-vn',
                             '-af', 'loudnorm=I=-14:TP=-1:LRA=11:print_format=json',
                             '-f', 'null', '-'], check=True, capture_output=True, text=True)
    data = json.loads(re.search(r'\{[^{}]+\}', result.stderr).group())
    return {'integrated_lufs': float(data['input_i']), 'true_peak_dbtp': float(data['input_tp'])}


def write_audio(ffmpeg, samples, output, filters=None):
    command = [*ffmpeg, '-f', 'f32le', '-ar', str(RATE), '-ac', '2', '-i', 'pipe:0']
    if filters:
        command += ['-af', filters]
    if output.suffix == '.wav':
        command += ['-c:a', 'pcm_s24le']
    subprocess.run([*command, '-y', str(output)], input=samples.astype('<f4', copy=False).tobytes(), check=True)


def build_mix(timeline, folder, ffmpeg):
    import math
    import numpy as np

    total = timeline['frames']*SAMPLES_PER_FRAME
    buses = {name: np.zeros((total, 2), dtype=np.float32) for name in ('game', 'music', 'sfx')}
    for segment in timeline['segments']:
        if segment['kind'] != 'play' or not segment['has_audio']:
            continue
        start, end = segment['start'], segment['end']
        decisive = segment['slow_at']
        source = audio_samples(ffmpeg, segment['source'], start, end-start)
        if not len(source):
            continue
        # Stretch each frame's audio span to match the same game-time map used by picture.
        mapping = speed_map(end-start, None if decisive is None else decisive-start)
        count = len(mapping)*SAMPLES_PER_FRAME
        coordinates = np.interp(np.arange(count), np.arange(len(mapping)+1)*SAMPLES_PER_FRAME,
                                np.array([*mapping, end-start])*RATE)
        source_axis = np.arange(len(source))
        block = np.stack([np.interp(coordinates, source_axis, channel, right=0) for channel in source.T], axis=1)
        rms = np.sqrt(np.mean(block**2))
        block *= min(8, 10**(-26/20)/max(rms, 1e-8))
        if decisive is not None:
            # Lower the slowed sound without masking the full-speed lead-in.
            speed = np.gradient(coordinates)
            block *= np.clip(speed, .5, 1)[:, None]**2
        fade = min(int(.2*RATE), count//2)
        if fade:
            block[:fade] *= np.linspace(0, 1, fade)[:, None]
            block[-fade:] *= np.linspace(1, 0, fade)[:, None]
        offset = segment['timeline_in']*SAMPLES_PER_FRAME
        buses['game'][offset:offset+count] = block
    for name in ('music', 'sfx'):
        for cue in timeline[name]:
            offset = round(cue['at']*RATE)
            source = audio_samples(ffmpeg, cue['path'], cue['source_start'], cue['seconds'])[:total-offset].copy()
            fade = min(round((.3 if name == 'music' else .01)*RATE), len(source)//2)
            if fade:
                source[:fade] *= np.linspace(0, 1, fade)[:, None]
                source[-fade:] *= np.linspace(1, 0, fade)[:, None]
            buses[name][offset:offset+len(source)] += source*10**(cue['gain_db']/20)
    for name, samples in buses.items():
        write_audio(ffmpeg, samples, folder/f'{name}.flac')
    master = sum(buses.values())
    if not np.any(master):
        write_audio(ffmpeg, master, folder/'master.wav')
        return {'samples': total, 'silent': True}
    path = folder/'master.wav'
    write_audio(ffmpeg, master, path, 'acompressor=threshold=0.158:ratio=2:knee=2:makeup=1,loudnorm=I=-14:TP=-1.5:LRA=11,aresample=48000')
    report = measure(ffmpeg, path)
    return {'samples': total, **{key: value if math.isfinite(value) else None for key, value in report.items()}}
