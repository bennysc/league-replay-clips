import argparse
import contextlib
import json
import os
import sys
from pathlib import Path
from .lcu import Client, download
from .sources import ingest, discover, lcu_game, lcu_roster, game_id, read, write
from . import __version__


@contextlib.contextmanager
def replay_lock():
    if os.name != 'nt':
        raise RuntimeError('Live replay commands require Windows')
    import msvcrt
    import tempfile

    path = Path(tempfile.gettempdir()) / 'league-replay-clips.lock'
    with path.open('a+b') as lock:
        lock.seek(0)
        try:
            msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
        except OSError as error:
            raise RuntimeError('Another League Replay Clips command owns the client') from error
        yield


def main(argv=None):
    for stream in (sys.stdout,sys.stderr):
        if hasattr(stream,'reconfigure'):
            stream.reconfigure(encoding='utf-8')
    p = argparse.ArgumentParser(description='Download Riot replays, identify highlights, capture clips and build reels.')
    p.add_argument('--version', action='version', version=f'league-clips {__version__}')
    sub = p.add_subparsers(dest='command', required=True)
    a = sub.add_parser('recent', help='List match IDs from the signed-in player’s history')
    a.add_argument('--count', type=int, choices=range(1, 21), default=10)
    a.add_argument('--league-root')
    a = sub.add_parser('download', help='Download and verify one replay without opening it')
    a.add_argument('match_id');a.add_argument('--league-root');a.add_argument('--receipt')
    a = sub.add_parser('ingest', help='Fetch match and timeline data from League or Riot Match-V5')
    a.add_argument('match_id');a.add_argument('--job',required=True);a.add_argument('--league-root')
    a.add_argument('--source', choices=['lcu', 'riot'], default='lcu')
    a = sub.add_parser('moments',help='Rank spatial/temporal kill clusters')
    a.add_argument('--job',required=True);a.add_argument('--gap',type=float,default=13);a.add_argument('--radius',type=float,default=3000)
    for name in ['doctor','load','sample','record','preview']:
        a = sub.add_parser(name)
        a.add_argument('--job',required=True);a.add_argument('--league-root')
        if name == 'load':a.add_argument('--replay-dir')
        if name == 'sample':
            a.add_argument('--start',type=float,required=True);a.add_argument('--end',type=float,required=True);a.add_argument('--step',type=float,default=.5)
        if name in ('record','preview'):
            a.add_argument('--plan',required=True);a.add_argument('--out',required=True);a.add_argument('--kind',choices=['video','audio'],default='video')
        if name == 'preview':
            a.add_argument('--start',type=float,required=True);a.add_argument('--end',type=float,required=True)
    a = sub.add_parser('plan',help='Generate a continuous starter story from a discovered moment')
    a.add_argument('--job',required=True);a.add_argument('--moment',required=True)
    a.add_argument('--mode',choices=['cinematic','gameplay'],default='cinematic');a.add_argument('--hero',type=int)
    a.add_argument('--speed', type=float, choices=[1, .25], default=1)
    a.add_argument('--yaw',type=float);a.add_argument('--pitch',type=float,default=20);a.add_argument('--out',required=True)
    a = sub.add_parser('compile',help='Offline semantic geometry validation and API keyframes')
    a.add_argument('--job',required=True);a.add_argument('--story',required=True);a.add_argument('--out',required=True)
    a = sub.add_parser('export',help='Synchronize 1x audio and export at normal playback speed')
    a.add_argument('--job',required=True);a.add_argument('--capture',required=True);a.add_argument('--audio',action='append',required=True)
    a.add_argument('--out',required=True);a.add_argument('--encoder',choices=['h264_nvenc','libx264'],default='libx264')
    a = sub.add_parser('reel', help='Join reviewed MP4 clips in the order given')
    a.add_argument('clips', nargs='*');a.add_argument('--project');a.add_argument('--out', required=True)
    args = p.parse_args(argv)
    try:
        if args.command == 'recent':
            result = Client(args.league_root).recent(args.count)
        elif args.command == 'download':
            match_id = game_id(args.match_id)
            client = Client(args.league_root)
            with replay_lock():
                game = lcu_game(client, match_id)
                result = download(client, match_id, game, lcu_roster(client, game))
            if args.receipt:
                write(args.receipt, result)
        elif args.command == 'ingest':
            result = ingest(args.match_id,args.job,args.source,args.league_root)
        elif args.command == 'moments':
            if args.gap <= 0 or args.radius <= 0:raise ValueError('Clustering gap and radius must be positive')
            rows = discover(args.job,args.gap,args.radius)
            result = [{k:v for k,v in r.items() if k not in ('kills','nearby_objectives','caveats')} for r in rows]
        elif args.command in ('load','doctor','sample'):
            from .runtime import Controller
            c = Controller(args.job,args.league_root)
            with replay_lock():
                if args.command == 'load':result = c.load(args.replay_dir)
                elif args.command == 'sample':result = c.sample(args.start,args.end,args.step)
                else:result = c.preflight()
        elif args.command == 'plan':
            from .planning import make_story
            result = make_story(args.job,args.moment,args.mode,args.hero,args.yaw,args.pitch,args.speed)
            write(args.out,result)
            result = {'story':str(Path(args.out).resolve()),'holds':len(result['shots'][0]['frames']),'status':'starter; compile and render for review'}
        elif args.command == 'compile':
            from .planning import compile_story
            result = compile_story(args.job,args.story,args.out)
            result = {'compiled':str(Path(args.out).resolve()),'takes':len(result['shots']), 'certificate':result['certificate'],
                      'warnings':[w for s in result['shots'] for w in s['warnings']]}
        elif args.command in ('record','preview'):
            from .media import record,trim_preview
            if args.command == 'preview':
                if args.kind != 'video':raise ValueError('Preview is a picture-framing excerpt; use record --kind audio for sound')
                plan=Path(args.out)/'preview-plan.json'
                write(plan,trim_preview(read(args.plan),args.start,args.end))
            else:plan=args.plan
            with replay_lock():
                result = record(args.job,plan,args.out,args.kind,args.league_root)
        elif args.command == 'reel':
            from .reel import build_reel, produce_reel
            if bool(args.project) == bool(args.clips):
                raise ValueError('Supply clips or one --project file')
            result = produce_reel(args.project, args.out) if args.project else build_reel(args.clips, args.out)
        else:
            from .media import deliver
            result = deliver(args.job,args.capture,args.audio,args.out,args.encoder)
            result = {'delivery':str((Path(args.out)/'clip.mp4').resolve()),'review':str((Path(args.out)/'index.html').resolve()),'media':result['delivery']}
        print(json.dumps(result,ensure_ascii=False,indent=2))
    except Exception as error:
        # Request errors can embed headers/credentials; report the actionable
        # operation error without serializing requests, lockfile or settings.
        print(f'{type(error).__name__}: {error}',file=sys.stderr)
        raise SystemExit(1)


if __name__ == '__main__':main()
