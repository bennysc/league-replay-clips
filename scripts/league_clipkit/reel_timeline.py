"""Portable timeline planning adapted from the Week 4 film editor."""
import math
from bisect import bisect_left
from pathlib import Path

from .sources import read

FPS = 60


def speed_at(game_time, decisive_time):
    """Week 4's smooth ramp into and out of the decisive play."""
    relative = game_time - decisive_time
    if relative < -1 or relative >= 1.15:
        return 1.0
    if relative < -.55:
        fraction = (relative + 1) / .45
        return 1 - .5 * fraction**2 * (3 - 2*fraction)
    if relative < .75:
        return .5
    fraction = (relative - .75) / .4
    return .5 + .5 * fraction**2 * (3 - 2*fraction)


def speed_map(duration, decisive_time):
    frames = []
    time = 0.0
    while time < duration - 1e-7:
        frames.append(time)
        time += speed_at(time, decisive_time)/FPS if decisive_time is not None else 1/FPS
    return frames


def compile_timeline(path):
    path = Path(path).resolve()
    spec = read(path)
    cursor = 0
    segments = []
    play_timings = []
    seen = set()
    for item in spec['clips']:
        source = (path.parent / item['path']).resolve(strict=True)
        if source in seen:
            raise ValueError(f'Repeated clip: {source}')
        seen.add(source)
        import av
        with av.open(str(source)) as media:
            video = media.streams.video[0]
            duration = float(video.duration * video.time_base) if video.duration else media.duration/1_000_000
            fps = float(video.average_rate)
            has_audio = bool(media.streams.audio)
        start = float(item.get('start', 0))
        end = float(item.get('end', duration))
        if not 0 <= start < end <= duration + .025:
            raise ValueError(f'Invalid trim for {source}')
        slow = item.get('slow_at')
        if slow is not None and not start + 1 <= slow <= end - 1.15:
            raise ValueError('slow_at needs one second before and 1.15 seconds after the decisive moment')
        if item.get('title'):
            frames = round(float(item.get('card_seconds', 2))*FPS)
            if not 1 <= frames <= FPS*30:
                raise ValueError('Card duration must be greater than zero and at most 30 seconds')
            art = item.get('art')
            segments.append({'kind': 'card', 'title': item['title'], 'subtitle': item.get('subtitle', ''),
                             'art': str((path.parent/art).resolve(strict=True)) if art else None,
                             'frames': frames, 'timeline_in': cursor})
            cursor += frames
        mapping = speed_map(end-start, None if slow is None else slow-start)
        play_timings.append((cursor, start, end, mapping))
        segments.append({'kind': 'play', 'source': str(source), 'start': start, 'end': end,
                         'frames': len(mapping), 'timeline_in': cursor, 'slow_at': slow,
                         'source_fps': fps, 'has_audio': has_audio, 'grade': bool(item.get('grade'))})
        cursor += len(mapping)
    if not segments:
        raise ValueError('The timeline needs at least one clip')
    cues = {}
    for bus in ('music', 'sfx'):
        cues[bus] = []
        for cue in spec.get(bus, []):
            offset = float(cue.get('source_start', 0))
            duration = float(cue['seconds'])
            gain = float(cue.get('gain_db', -22 if bus == 'music' else -18))
            if 'sync' in cue:
                if 'at' in cue:
                    raise ValueError('Set cue timing with at or sync')
                sync = cue['sync']
                number = sync['clip']
                if not isinstance(number, int) or not 1 <= number <= len(play_timings):
                    raise ValueError('Cue sync clip must be a 1-based clip number')
                frame, beginning, ending, mapping = play_timings[number-1]
                action = float(sync['clip_time'])
                arrival = float(sync['audio_time'])
                if not beginning <= action < ending or not offset <= arrival < offset+duration:
                    raise ValueError('Cue sync needs a retained clip time and an arrival inside the audio excerpt')
                start = (frame + bisect_left(mapping, action-beginning))/FPS - (arrival-offset)
                if start < 0:
                    duration += start
                    offset -= start
                    start = 0
            else:
                start = float(cue['at'])
            if not all(map(math.isfinite, (start, offset, duration, gain))) or not 0 <= start < cursor/FPS or offset < 0 or duration <= 0:
                raise ValueError(f'Invalid {bus} cue timing or gain')
            cues[bus].append({**cue, 'path': str((path.parent/cue['path']).resolve(strict=True)),
                              'at': start, 'source_start': offset, 'seconds': min(duration, cursor/FPS-start), 'gain_db': gain})
    return {'version': 1, 'fps': FPS, 'frames': cursor, 'segments': segments, **cues,
            'title': spec.get('title', 'Highlight Reel'), 'credits': spec.get('credits', [])}
