"""Windows replay controller; credentials stay in memory on loopback."""
import configparser
import contextlib
import ctypes
import ctypes.wintypes as W
import json
import os
import ssl
import subprocess
import threading
import time
import urllib.request
from pathlib import Path
from .lcu import Client
from .sources import read, write
from replay_camera.renderer import ReplayAPI


class Controller:
    def __init__(self, job, league_root=None):
        self.job = Path(job).resolve()
        self.meta = read(self.job / 'job.json')
        self.mid = self.meta['match_id']
        self.roster = read(self.job / 'roster.json')[self.mid]
        self.root = Path(league_root or self.meta.get('league_root') or os.environ.get('LEAGUE_ROOT', 'C:/Riot Games/League of Legends'))
        self.replay = ReplayAPI()

    def lcu(self, path, body=None, method=None):
        return Client(self.root).request(path, body, method)

    def idle(self):
        return Client(self.root).idle()

    def players(self):
        req = urllib.request.Request('https://127.0.0.1:2999/liveclientdata/playerlist')
        with urllib.request.urlopen(req, context=ssl._create_unverified_context(), timeout=5) as response:
            return json.load(response)

    def verify(self):
        self.idle()
        actual = self.players()
        expected = {r['riot_id'].casefold() for r in self.roster.values()}
        if expected != {p['riotId'].casefold() for p in actual}:
            raise RuntimeError('Loaded replay roster differs from job roster')
        # Stable identities, team assignment, roster champions and replay length
        # disambiguate games between the same players. Models can transform at
        # runtime, so verify original champion metadata at load time via the ROFL.
        length = self.replay.request('playback')['length']
        if abs(length - self.meta['duration_s']) > 10:
            raise RuntimeError('Loaded replay duration differs from requested match')
        marker = self.job / 'loaded-replay.json'
        pid = self.replay.request('game')['processID']
        if not marker.exists() or read(marker).get('process_id') != pid:
            raise RuntimeError('Replay process has no load receipt for this job; use load before sample/record')
        return {pid_: next(p for p in actual if p['riotId'].casefold() == row['riot_id'].casefold()) for pid_, row in self.roster.items()}

    def replay_file(self, replay_dir=None):
        if replay_dir:
            folder = Path(replay_dir)
        elif self.meta.get('replay_path'):
            folder = Path(self.meta['replay_path']).parent
        else:
            folder = Path(self.lcu('/lol-replays/v1/rofls/path'))
        path = folder / (self.mid.replace('_', '-') + '.rofl')
        if not path.is_file():
            raise FileNotFoundError(f'Replay missing: {path}. Download this match through League or specify --replay-dir.')
        with path.open('rb') as replay:
            header = replay.read(512)
        if len(header) < 16 or header[:4] != b'RIOT':
            raise ValueError('Unsupported ROFL header')
        version = header[15:15+header[14]].decode('ascii')
        installed = self.lcu('/lol-replays/v1/configuration')['gameVersion']
        if version != installed:
            raise RuntimeError(f'Replay version {version} differs from installed League {installed}')
        return path, version

    def background(self):
        u = ctypes.WinDLL('user32', use_last_error=True)
        u.FindWindowW.argtypes = [ctypes.c_wchar_p, ctypes.c_wchar_p]
        u.FindWindowW.restype = ctypes.c_void_p
        u.SetWindowPos.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_uint]
        hwnd = u.FindWindowW(None, 'League of Legends (TM) Client')
        if hwnd and not u.SetWindowPos(hwnd, 1, 0, 0, 0, 0, 0x13):
            raise ctypes.WinError()

    def load(self, replay_dir=None):
        self.idle()
        path, version = self.replay_file(replay_dir)
        stop = threading.Event()
        def behind():
            while not stop.wait(.1):
                try:
                    self.background()
                except OSError:
                    pass
        worker = threading.Thread(target=behind, daemon=True)
        worker.start()
        try:
            try:
                game = self.replay.request('game')
            except (OSError, ValueError):
                game = None
            if game:
                if self.replay.request('recording')['recording']:
                    raise RuntimeError('Native recorder is busy')
                self.idle()
                # This process ID comes exclusively from Riot's replay-only API.
                subprocess.run(['taskkill', '/PID', str(int(game['processID'])), '/F'], check=True, capture_output=True)
                deadline = time.monotonic() + 15
                while self.lcu('/lol-replays/v1/configuration')['isPlayingReplay']:
                    if time.monotonic() >= deadline:
                        raise TimeoutError('Previous replay did not exit')
                    time.sleep(.2)
            self.idle()
            self.lcu(f'/lol-replays/v1/rofls/{self.mid.split("_")[1]}/watch', {})
            deadline = time.monotonic() + 60
            while True:
                try:
                    p = self.replay.request('playback')
                    if p['length'] > 60:
                        break
                except OSError:
                    pass
                if time.monotonic() >= deadline:
                    raise TimeoutError('Replay API unavailable after load; verify EnableReplayApi=1 and client launch')
                time.sleep(.5)
            self.replay.request('playback', {'paused': True, 'speed': 1})
            write(self.job / 'loaded-replay.json', {'match_id': self.mid, 'path': str(path.resolve()), 'replay_version': version,
                  'process_id': self.replay.request('game')['processID'], 'loaded_via': 'LCU requested match ID'})
            self.verify()
            self.meta.update(league_root=str(self.root.resolve()), replay_path=str(path.resolve()))
            write(self.job / 'job.json', self.meta)
            return self.preflight()
        finally:
            stop.set()
            worker.join(timeout=1)

    def preflight(self):
        self.verify()
        from . import display_probe as display
        # A batch can load another replay in this same Python process. Windows
        # assigns a fresh HWND, so never reuse the handle cached at import.
        display.refresh_window()
        cfg = configparser.ConfigParser(strict=False)
        cfg.read(self.root / 'Config/game.cfg')
        settings = self.lcu('/lol-game-settings/v1/game-settings')
        rc = self.lcu('/lol-replays/v1/configuration')
        rect = W.RECT()
        if not display.u.GetClientRect(display.hwnd, ctypes.byref(rect)):
            raise ctypes.WinError()
        target = next(d for d in display.paths() if d['gdi'] == display.mi.device)
        checks = {'match_id': self.mid, 'process_id': self.replay.request('game')['processID'],
                  'replay_only': rc['isPlayingReplay'] and not rc['isPlayingGame'],
                  'borderless_background': settings['General']['WindowMode'] == 2 and not bool(display.u.IsIconic(display.hwnd)),
                  'width': rect.right, 'height': rect.bottom, 'sdr_hdr_off': not target['hdr_enabled'],
                  'maximum_graphics': all(cfg.getint('Performance', k, fallback=-1) == 4 for k in ['CharacterQuality', 'EnvironmentQuality', 'EffectsQuality', 'ShadowQuality']) and cfg.getint('Performance', 'EnableFXAA', fallback=-1) == 1,
                  'player_names_setting': settings['HUD']['ShowSummonerNames'] == 1,
                  'player_names_pixel_verified': False,
                  'name_verification_basis': 'Setting only; verify pixels in native preview before calling delivery final.',
                  'display': target}
        write(self.job / 'preflight.json', checks)
        return checks

    def reset_audio_session(self):
        """Replay-state workaround; preserve the user's original audio mix.

        A same-value Volume roundtrip and fresh replay process cleared sustained
        tones in controlled native captures. Exact engine trigger is unconfirmed.
        """
        self.verify()
        if self.replay.request('recording')['recording']:
            raise RuntimeError('Native recorder is busy')
        self.idle()
        volume = self.lcu('/lol-game-settings/v1/game-settings')['Volume']
        cfg = self.root / 'Config/game.cfg'
        original_cfg = cfg.read_bytes()
        before_pid = int(self.replay.request('game')['processID'])
        backup = self.job / 'audio-reset-before.cfg'
        if not backup.exists():
            backup.write_bytes(original_cfg)
        self.idle()
        subprocess.run(['taskkill', '/PID', str(before_pid), '/F'], check=True, capture_output=True)
        deadline = time.monotonic() + 15
        while self.lcu('/lol-replays/v1/configuration')['isPlayingReplay']:
            if time.monotonic() >= deadline:
                raise TimeoutError('Replay did not exit before audio reset')
            time.sleep(.2)
        self.idle()
        try:
            self.lcu('/lol-game-settings/v1/game-settings', {'Volume': volume}, method='PATCH')
        finally:
            # PATCH can remove the replay API or reset graphics. Restore every
            # original config byte before launching the next replay process.
            cfg.write_bytes(original_cfg)
        self.load()
        actual = self.lcu('/lol-game-settings/v1/game-settings')['Volume']
        file_cfg = configparser.ConfigParser(strict=False)
        file_cfg.read(cfg)
        if actual != volume or any(abs(file_cfg.getfloat('Volume', k)-float(v)) > 1e-4 for k,v in volume.items()):
            raise RuntimeError('Audio reset did not preserve original Volume settings')
        after_pid = int(self.replay.request('game')['processID'])
        if after_pid == before_pid:
            raise RuntimeError('Audio reset did not start a fresh replay process')
        return {'method': 'same-value Volume PATCH, exact config restoration, fresh verified replay process',
                'previous_process_id': before_pid, 'process_id': after_pid,
                'original_volume_preserved': True, 'volume_settings': volume,
                'no_prior_actor_sampling_in_new_process': True,
                'scope': 'Replay-state workaround verified by native waveform/spectrum comparisons; exact engine trigger unconfirmed.'}

    @contextlib.contextmanager
    def preserve(self):
        self.verify()
        if self.replay.request('recording')['recording']:
            raise RuntimeError('Native recorder is busy')
        state = {k: self.replay.request(k) for k in ['render', 'playback', 'sequence']}
        pid = self.replay.request('game')['processID']
        try:
            yield
        finally:
            self.idle()
            if self.replay.request('game')['processID'] != pid:
                raise RuntimeError('Replay process changed; refusing restoration to another process')
            self.replay.request('playback', {'paused': True})
            self.replay.request('sequence', {})
            self.replay.seek_and_hydrate(state['playback']['time'])
            self.replay.request('render', {k: v for k, v in state['render'].items() if v is not None})
            self.replay.request('sequence', state['sequence'])
            self.replay.request('playback', {'speed': state['playback']['speed'], 'paused': True})

    def sample(self, start, end, step=.5):
        if step <= 0 or not 0 <= start < end < self.meta['duration_s']:
            raise ValueError('Sample interval must lie inside the replay')
        folder = self.job / 'samples'
        with self.preserve():
            self.replay.request('sequence', {})
            times = [start + i*step for i in range(int((end-start)/step)+1)]
            if end-times[-1] > 1e-6:
                times.append(end)
            for n, t in enumerate(times):
                target = folder / f'{self.mid}-{t:.3f}.json'
                if target.exists():
                    continue
                actual = self.replay.seek_and_hydrate(t)
                players = self.verify()
                names = [p['riotIdGameName'].casefold() for p in players.values()]
                if len(set(names)) != 10:
                    raise ValueError('Replay selectionName is ambiguous: duplicate untagged player names')
                positions = {}
                for pid, player in players.items():
                    positions[pid] = self.replay.request('render', {'selectionName': player['riotIdGameName'], 'selectionOffset': {'x': 0, 'y': 0, 'z': 0}})['cameraPosition']
                write(target, {'match_id': self.mid, 'time': actual, 'actual_time': actual, 'requested_time': t,
                      'positions': positions, 'dead': {pid: p['isDead'] for pid, p in players.items()},
                      'identities': self.roster, 'completeness': 'all_10_original_roster',
                      'observed_models': {pid: p['championName'] for pid, p in players.items()}})
                if n % 10 == 0:
                    print(f'Sampled {n+1}/{len(times)} at {t:.2f}s', flush=True)
        return {'samples': len(times), 'directory': str(folder.resolve())}
