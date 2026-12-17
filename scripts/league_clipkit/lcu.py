"""Local League Client API transport and replay acquisition."""
import base64
import hashlib
import json
import os
import ssl
import struct
import time
import urllib.error
import urllib.request
from pathlib import Path
from urllib.parse import quote


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


class Client:
    def __init__(self, league_root=None):
        self.root = Path(league_root or os.environ.get('LEAGUE_ROOT', 'C:/Riot Games/League of Legends'))

    def request(self, path, body=None, method=None):
        if not path.startswith('/lol-'):
            raise ValueError('Expected a League client endpoint')
        try:
            _, _, port, password, _ = (self.root / 'lockfile').read_text().strip().split(':')
        except FileNotFoundError:
            raise RuntimeError('Open and sign into League, or set LEAGUE_ROOT to its install folder') from None
        token = base64.b64encode(f'riot:{password}'.encode()).decode()
        request = urllib.request.Request(
            f'https://127.0.0.1:{int(port)}{path}',
            data=None if body is None else json.dumps(body).encode(),
            headers={'Authorization': f'Basic {token}', 'Content-Type': 'application/json'},
            method=method,
        )
        opener = urllib.request.build_opener(
            urllib.request.ProxyHandler({}), NoRedirect(),
            urllib.request.HTTPSHandler(context=ssl._create_unverified_context()),
        )
        with opener.open(request, timeout=15) as response:
            raw = response.read()
        return json.loads(raw) if raw else None

    def idle(self):
        phase = self.request('/lol-gameflow/v1/gameflow-phase')
        config = self.request('/lol-replays/v1/configuration')
        if config['isPlayingGame'] or phase not in ('None', 'Lobby'):
            raise RuntimeError(f'League is busy ({phase}). Return to the client lobby before replay work.')
        return config

    def recent(self, count):
        player = self.request('/lol-summoner/v1/current-summoner')
        path = f'/lol-match-history/v1/products/lol/{quote(player["puuid"], safe="")}/matches'
        result = self.request(f'{path}?begIndex=0&endIndex={count-1}')
        return [{
            'match_id': f'{game.get("platformId") or result["platformId"]}_{game["gameId"]}',
            'created': game.get('gameCreationDate'), 'duration_s': game.get('gameDuration'),
            'game_type': game.get('gameType'), 'mode': game.get('gameMode'),
        } for game in result['games']['games'][:count]]


def read_rofl(path):
    with path.open('rb') as replay:
        header = replay.read(512)
        if len(header) < 16 or header[:4] != b'RIOT' or struct.unpack_from('<H', header, 4)[0] != 2:
            raise ValueError('Expected a complete ROFL2 replay')
        version = header[15:15+header[14]].decode('ascii')
        replay.seek(-4, 2)
        length = struct.unpack('<I', replay.read(4))[0]
        if not 0 < length < min(replay.tell()-512, 8*1024*1024):
            raise ValueError('Invalid ROFL metadata length')
        replay.seek(-length-4, 2)
        metadata = json.loads(replay.read(length))
    return version, metadata, json.loads(metadata['statsJson'])


def download(client, match_id, game, roster, timeout=180):
    number = match_id.split('_')[1]
    installed = client.idle()['gameVersion']
    folder = Path(client.request('/lol-replays/v1/rofls/path'))
    path = folder / f'{match_id.replace("_", "-")}.rofl'
    endpoint = f'/lol-replays/v1/metadata/{number}'
    try:
        status = client.request(endpoint)
    except urllib.error.HTTPError as error:
        if error.code != 404:
            raise
        status = {}
    if not path.is_file() or status.get('state') != 'watch':
        if game['gameVersion'] != installed:
            raise RuntimeError(f'Game build {game["gameVersion"]} differs from installed League {installed}')
        if not path.exists():
            client.idle()
            client.request(f'/lol-replays/v2/metadata/{number}/create', {
                'gameVersion': game['gameVersion'], 'gameType': game['gameType'],
                'queueId': game['queueId'],
                'gameEnd': game.get('gameEndTimestamp') or game['gameCreation'] + game['gameDuration']*1000,
            })
            status = client.request(endpoint)
            if status.get('state') not in ('watch', 'downloading'):
                client.idle()
                client.request(f'/lol-replays/v1/rofls/{number}/download', {'componentType': 'match-history'})
        elif not status:
            raise RuntimeError(f'Existing replay has no client metadata: {path}. Keep the original and register it through Match History.')
    deadline = time.monotonic() + timeout
    while True:
        client.idle()
        status = client.request(endpoint)
        state = status.get('state')
        if state == 'watch' and path.is_file():
            break
        if state in {'incompatible', 'lost', 'download_error', 'downloadError', 'unavailable', 'retryDownload'}:
            raise RuntimeError(f'League reports replay state {state}')
        if time.monotonic() >= deadline:
            raise TimeoutError(f'Replay did not become watchable within {timeout:g}s (state: {state})')
        time.sleep(1)
    version, metadata, stats = read_rofl(path)
    expected = {(player['puuid'].casefold(), player['team']) for player in roster.values()}
    actual = {(player['PUUID'].casefold(), int(player['TEAM'])) for player in stats}
    if len(stats) != 10 or len(expected) != 10 or actual != expected:
        raise ValueError('Replay roster or team assignment differs from the original match')
    if version != installed or version != game['gameVersion']:
        raise ValueError('Replay build does not match the game and installed League')
    if abs(metadata['gameLength']/1000 - game['gameDuration']) >= 5:
        raise ValueError('Replay duration differs from match history')
    with path.open('rb') as replay:
        digest = hashlib.sha256()
        for block in iter(lambda: replay.read(1024*1024), b''):
            digest.update(block)
    return {'path': str(path.resolve()), 'sha256': digest.hexdigest(), 'build': version,
            'duration_s': metadata['gameLength']/1000, 'state': state, 'roster_verified': True}
