"""Starter shot authoring plus the semantic camera compiler."""
import copy
import math
from pathlib import Path
from .sources import read, write
from replay_camera import CompileError, Compiler, WorldCache
from replay_camera.compiler import sample_times
from .gameplay import fit_gameplay


def world_for(job):
    job = Path(job)
    mid = read(job / 'job.json')['match_id']
    return WorldCache.load(job / 'samples', mid, job / 'roster.json')


def hold_intervals(start, end, kills, move_seconds=1.2, anticipate=False):
    # Moves cannot consume the protected kill/death-animation window. Long
    # action holds are intentional when deaths arrive in quick succession.
    protected = [(e['timestamp_ms']/1000-.75, e['timestamp_ms']/1000+1.75) for e in kills]
    holds = []
    a = start
    while end-a > 7:
        b = a + 3.2
        if anticipate and any(b < y and b+move_seconds > x for x,y in protected):
            before = [x-move_seconds-.02 for x,y in protected if a+1.2 <= x-move_seconds-.02 < b]
            if before:b=min(before)
        while b + move_seconds + 2 < end and any(b < y and b+move_seconds > x for x, y in protected):
            b += .25
        if b+move_seconds+2 >= end:
            break
        holds.append((a, b))
        a = b + move_seconds
    holds.append((a, end))
    return holds


def make_story(job, moment_id, mode='cinematic', hero=None, yaw=None, pitch=20, speed=1):
    job = Path(job)
    moment = next(m for m in read(job / 'moments.json') if m['id'] == moment_id)
    w = world_for(job)
    hero = hero or moment['hero']
    start, end = moment['start'], moment['end']
    intervals = hold_intervals(start, end, moment['kills'], anticipate=mode=='gameplay')
    if yaw is None:
        first = moment['kills'][0]
        d = w.at(first['timestamp_ms']/1000-.2, [hero, first['victim_id']])
        a, b = d['positions'][str(hero)], d['positions'][str(first['victim_id'])]
        yaw = math.degrees(math.atan2(b['x']-a['x'], b['z']-a['z']))
    local = set(moment['participants'])
    # Include every living actor near the fight, including non-assisting front
    # lines. Distant players remain in the cache but need not be in frame.
    for t in sample_times(start, end, .5):
        d = w.at(t, list(w.roster))
        seeds = [d['positions'][str(p)] for p in moment['participants'] if not d['dead'][str(p)]]
        local.update(int(pid) for pid, p in d['positions'].items() if not d['dead'][pid] and any(math.hypot(p['x']-q['x'], p['z']-q['z']) < 2400 for q in seeds))
    local.discard(hero)
    priorities = [{'participant_id': e['victim_id'], 'start': e['timestamp_ms']/1000-.6,
                   'end': min(end, e['timestamp_ms']/1000+1.75), 'hold_last_alive': True,
                   'provenance': {'source': 'Riot timeline exact death time; authored conservative animation hold'}} for e in moment['kills']]
    priorities += [{'participant_id': e['killer_id'], 'start': e['timestamp_ms']/1000-.6,
                    'end': min(end, e['timestamp_ms']/1000+1.75), 'hold_last_alive': True,
                    'provenance': {'source': 'Riot timeline killer identity; preserve both sides of the finishing interaction'}} for e in moment['kills'] if e.get('killer_id') and e['killer_id'] != hero]
    frames = []
    for i, (a, b) in enumerate(intervals):
        f = {'id': f'frame-{i+1}', 'at': a, 'hold_until': b, 'composition': 'ensemble',
             'camera': {'yaw': yaw, 'pitch': pitch, 'fov': 48}}
        if mode == 'cinematic':
            f['tracking'] = {'subject_id': hero, 'distance': 1400, 'max_distance': 6000,
                'distance_mode': 'spatial', 'anchor_height': 85 if w.roster[str(hero)]['original_champion'].lower() == 'amumu' else 140,
                'center_band': [1/3, 2/3], 'screen_y': .55, 'background_subjects': sorted(local),
                'min_background_fraction': .6, 'priority_subjects': priorities if i == 0 else [],
                'response_seconds': .4, 'max_screen_speed': .1, 'max_subject_speed': 4000,
                'max_elevation_variation': 120, 'on_subject_loss': 'freeze'}
        else:
            f['include'] = []
            f['camera'] = {'yaw': 0, 'pitch': 56, 'fov': 40}
        frames.append(f)
    moves = [{'from': a['id'], 'to': b['id'], 'start': a['hold_until'], 'end': b['at'],
              'translation': {'kind': 'arc', 'bend': 40}, 'rotation': {'kind': 'interpolate'}, 'zoom': 'locked', 'coverage': 'union'} for a, b in zip(frames, frames[1:])]
    events = [{'kind': 'death', 'participant_id': e['victim_id'], 'at': e['timestamp_ms']/1000,
               'hold_until': min(end, e['timestamp_ms']/1000+1.75), 'provenance': {'source': 'Riot timeline death time; animation requires native review'}} for e in moment['kills']]
    events.append({'kind': 'play_end', 'at': end-2, 'hold_until': end, 'provenance': {'source': 'Automatic three-second post-kill tail; extend if replay reveals a continuing play'}})
    if mode == 'cinematic':
        # Timed last-alive priorities allow moving aftermath coverage. Static
        # settle_events instead require a genuinely stopped camera.
        frames[-1]['tracking']['stop_at'] = end-2
        events = events[-1:]
    shot = {'id': moment_id+'-'+mode, 'mode': mode, 'hero': hero, 'subjects': [], 'scope': 'explicit',
            'start': start, 'end': end, 'speed': speed, 'labels': 'native', 'frames': frames, 'moves': moves, 'settle_events': events}
    if mode == 'gameplay':
        anchor=moment['kills'][0].get('killer_id') or hero
        if any(w.at(t,[anchor])['dead'][str(anchor)] for t in sample_times(start,end,.5)):
            anchor=hero
        shot.update(hero=anchor,scope='all_local',local_presence='per_time',local_radius=1800,local_centers=[anchor])
    story = {'version': 1, 'match_id': w.samples[0]['match_id'],
             'description': 'Generated starter: continuous connected framing. Native terrain, ability timing and full-play ending require review.',
             'policy': {'max_move_seconds': 8, 'min_shot_output_seconds': 3}, 'shots': [shot]}
    if w.roster[str(hero)]['original_champion'].lower() == 'amumu':
        story['body_envelopes'] = [{'participant_id': hero, 'start': start, 'end': end+.01, 'height': 170, 'radius': 85,
                                  'provenance': {'source': 'Prior native Amumu silhouette calibration; approximate body envelope'}}]
    if mode == 'gameplay':
        story['description'] += f' Highlight identity is participant {hero}; gameplay framing anchors the current local fight around participant {shot["hero"]}.'
        try:
            fit_gameplay(w, story, [hero, *sorted(local)])
        except (ValueError, CompileError):
            # A fixed establishing view is useful when no protected camera
            # move fits the chase. Apply the same geometry checks to it.
            wide = copy.deepcopy(frames[0])
            wide.update(at=start, hold_until=end)
            shot.update(frames=[wide], moves=[])
            fit_gameplay(w, story, [hero, *sorted(local)])
    return story



def compile_story(job, story_path, target):
    w = world_for(job)
    story = read(story_path)
    if story['match_id'] != read(Path(job)/'job.json')['match_id']:
        raise ValueError('Story belongs to a different match')
    compiled = Compiler(w).compile(story)
    speed = compiled['shots'][0]['speed']
    fps = round(30/speed)
    compiled['output'].update(fps=fps)
    compiled['delivery_policy'] = {'capture_speed': speed, 'minimum_measured_wall_fps': 30,
                                   'output_game_speed': 1, 'fps': fps, 'audio_speed': 1}
    write(target, compiled)
    return compiled
