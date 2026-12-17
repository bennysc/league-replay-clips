"""Riot match ingestion and spatial/temporal highlight discovery."""
import collections
import datetime
import hashlib
import json
import math
import os
import re
import urllib.error
import urllib.request
from pathlib import Path

from .lcu import Client, NoRedirect


def read(path):
    return json.loads(Path(path).read_text(encoding='utf-8-sig'))


def write(path, value):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2), encoding='utf-8')


REGIONS = {
    **dict.fromkeys(('NA1', 'BR1', 'LA1', 'LA2'), 'americas'),
    **dict.fromkeys(('EUW1', 'EUN1', 'TR1', 'RU', 'ME1'), 'europe'),
    **dict.fromkeys(('JP1', 'KR'), 'asia'),
    **dict.fromkeys(('OC1', 'SG2', 'TW2', 'VN2', 'PH2', 'TH2'), 'sea'),
}


def game_id(value):
    match_id = value.strip().upper().replace('-', '_')
    if not re.fullmatch(r'[A-Z0-9]+_[0-9]+', match_id):
        raise ValueError('Expected a Riot match ID such as NA1_1234567890')
    return match_id


def lcu_game(client, match_id):
    platform, number = match_id.split('_')
    game = client.request(f'/lol-match-history/v1/games/{number}')
    if str(game['gameId']) != number or game['platformId'].upper() != platform:
        raise ValueError('League returned a different match or platform')
    return game


def player_row(pid, team, name, tag, puuid, champion):
    if not name or not tag or not puuid or not champion:
        raise ValueError(f'Incomplete Riot identity or champion for participant {pid}')
    return {'participant_id': pid, 'team': team, 'name': name, 'tag': tag,
            'riot_id': f'{name}#{tag}', 'puuid': puuid, 'original_champion': champion}


def lcu_roster(client, game):
    aliases = {champion['id']: champion['alias'] for champion in
               client.request('/lol-game-data/assets/v1/champion-summary.json')}
    identities = {row['participantId']: row['player'] for row in game['participantIdentities']}
    roster = {}
    for row in game['participants']:
        pid = row['participantId']
        player = identities[pid]
        roster[str(pid)] = player_row(pid, row['teamId'], player.get('gameName'), player.get('tagLine'),
                                      player.get('puuid'), aliases.get(row['championId']))
    return roster


def riot_get(match_id, suffix):
    key = os.environ.get('RIOT_API_KEY')
    if not key:
        raise ValueError('Set RIOT_API_KEY in your environment to use Match-V5')
    region = REGIONS.get(match_id.split('_')[0])
    if not region:
        raise ValueError('No Match-V5 route for that platform. Try --source lcu.')
    url = f'https://{region}.api.riotgames.com/lol/match/v5/matches/{match_id}{suffix}'
    opener = urllib.request.build_opener(NoRedirect())
    with opener.open(urllib.request.Request(url, headers={'X-Riot-Token': key}), timeout=30) as response:
        return json.load(response)


def normalized_events(frames):
    events = []
    for frame in frames:
        for event in frame['events']:
            position = event.get('position') or {}
            events.append({
                'timestamp_ms': event['timestamp'], 'type': event['type'],
                'participant_id': event.get('participantId'), 'killer_id': event.get('killerId'),
                'victim_id': event.get('victimId'), 'x': position.get('x'), 'y': position.get('y'),
                'detail': {key: value for key, value in event.items() if key not in ('timestamp', 'type', 'position')},
            })
    return sorted(events, key=lambda event: event['timestamp_ms'])


def ingest(value, job, source='lcu', league_root=None):
    match_id = game_id(value)
    job = Path(job).resolve()
    if (job / 'job.json').exists():
        raise FileExistsError('Job already exists. Choose a new folder to preserve its source data.')
    if source == 'lcu':
        client = Client(league_root)
        match = lcu_game(client, match_id)
        if match.get('mapId') != 11:
            raise ValueError("Only Summoner's Rift matches are supported")
        roster = lcu_roster(client, match)
        try:
            timeline = client.request(f"/lol-match-history/v1/game-timelines/{match_id.split('_')[1]}")
        except urllib.error.HTTPError as error:
            if error.code != 404:
                raise
            raise RuntimeError('League has no timeline for this match. Try --source riot with a Riot API key.') from None
        frames = timeline['frames']
        duration = match['gameDuration']
    else:
        match = riot_get(match_id, '')
        timeline = riot_get(match_id, '/timeline')
        if any(payload['metadata']['matchId'] != match_id for payload in (match, timeline)):
            raise ValueError('Match-V5 returned a different match')
        info = match['info']
        if info.get('mapId') != 11:
            raise ValueError("Only Summoner's Rift matches are supported")
        roster = {str(row['participantId']): player_row(
            row['participantId'], row['teamId'], row.get('riotIdGameName'), row.get('riotIdTagline'),
            row.get('puuid'), row.get('championName')) for row in info['participants']}
        frames = timeline['info']['frames']
        duration = info['gameDuration']
        if duration > 100_000:  # Older Match-V5 games report milliseconds.
            duration /= 1000
    if set(roster) != set(map(str, range(1, 11))) or not frames or duration <= 0:
        raise ValueError('Expected a completed 10-player match with timeline frames')
    sources = []
    for name, payload in [('match', match), ('timeline', timeline)]:
        target = job / 'data' / f'{name}.json'
        write(target, payload)
        sources.append({'provider': source, 'file': f'data/{name}.json',
                        'sha256': hashlib.sha256(target.read_bytes()).hexdigest()})
    write(job / 'data/events.json', normalized_events(frames))
    write(job / 'roster.json', {match_id: roster})
    meta = {'version': 1, 'match_id': match_id, 'duration_s': duration, 'preferred_subject': None,
            'created_utc': datetime.datetime.now(datetime.timezone.utc).isoformat(), 'sources': sources}
    if league_root:
        meta['league_root'] = str(Path(league_root).resolve())
    write(job / 'job.json', meta)
    return meta


def distance(a, b):
    return math.hypot(a['x'] - b['x'], a['y'] - b['y'])


def discover(job, gap=13, radius=3000):
    """Connected kill clusters; unrelated same-time events in other lanes stay separate.

    Spatial proximity is a heuristic, not a claim of a single continuous fight.
    """
    job = Path(job)
    meta = read(job / 'job.json')
    roster = read(job / 'roster.json')[meta['match_id']]
    events = read(job / 'data/events.json')
    kills = [e for e in events if e['type'] == 'CHAMPION_KILL' and e.get('x') is not None and e.get('y') is not None]
    kills.sort(key=lambda e: e['timestamp_ms'])
    parents = list(range(len(kills)))
    def root(i):
        while parents[i] != i:
            parents[i] = parents[parents[i]]
            i = parents[i]
        return i
    for i, a in enumerate(kills):
        for j in range(i + 1, len(kills)):
            b = kills[j]
            if b['timestamp_ms'] - a['timestamp_ms'] > gap * 1000:
                break
            if distance(a, b) <= radius:
                parents[root(j)] = root(i)
    clusters = collections.defaultdict(list)
    for i, e in enumerate(kills):
        clusters[root(i)].append(e)
    rows = []
    for group in clusters.values():
        a, b = group[0]['timestamp_ms'] / 1000, group[-1]['timestamp_ms'] / 1000
        counts = collections.Counter(e['killer_id'] for e in group if e.get('killer_id'))
        hero = max(counts, key=lambda pid: (counts[pid], pid == meta.get('preferred_subject')), default=None)
        if hero is None:
            continue
        involved = set()
        for e in group:
            involved.update(p for p in (e.get('killer_id'), e.get('victim_id'), *(e.get('detail') or {}).get('assistingParticipantIds', [])) if p)
        nearby = [e for e in events if e['type'] == 'ELITE_MONSTER_KILL' and a - 12 <= e['timestamp_ms'] / 1000 <= b + 12
                  and e.get('x') is not None and any(distance(e, k) <= radius for k in group)]
        teams = collections.Counter(roster[str(e['victim_id'])]['team'] for e in group if str(e.get('victim_id')) in roster)
        same_team_deaths = [teams[100], teams[200]]
        reasons = []
        if max(counts.values(), default=0) >= 2:
            reasons.append('multi_kill_candidate')
        if len(group) >= 3 and all(same_team_deaths):
            reasons.append('two_sided_fight_3plus_deaths')
        if min(same_team_deaths) >= 3:
            reasons.append('three_deaths_on_each_team')
        if len(group) >= 3 and nearby:
            reasons.append('objective_adjacent_3plus_deaths')
        if len(group) >= 3:
            reasons.append('fight_3plus_deaths')
        interest = len(group) * 2 + max(counts.values(), default=0) * 1.5 + bool(nearby) * 2 + bool(all(same_team_deaths)) * 2
        followups = [e for e in kills if b < e['timestamp_ms']/1000 <= b+25 and e not in group
                     and any(distance(e,k) <= 6500 for k in group)
                     and e.get('killer_id') in involved]
        rows.append({'id': f'play-{round(a*1000)}', 'first_kill': a, 'last_kill': b, 'start': max(0, a-12), 'end': min(meta['duration_s']-.15, b+3),
                     'hero': hero, 'participants': sorted(involved), 'deaths': len(group), 'deaths_by_team': dict(teams),
                     'max_kills_by_one_player': max(counts.values(), default=0), 'reasons': reasons,
                     'visual_interest_score': interest,
                     'title': f"{roster[str(hero)]['original_champion']} · {len(group)} deaths · {int(a)//60}:{int(a)%60:02}",
                     'kills': group, 'nearby_objectives': nearby, 'possible_followup_kills': followups,
                     'caveats': ['Automatic cluster: check approach, chase continuity and aftermath in replay.', 'Multi-kill candidate uses a time/space cluster; official streak and exact cast times require replay verification.', 'Nearby objective does not prove contest; damage recaps give death times, not ability cast times.']})
    rows.sort(key=lambda r: (-r['visual_interest_score'], r['first_kill']))
    write(job / 'moments.json', rows)
    return rows
