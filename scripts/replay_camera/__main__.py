"""Offline command line. No recording command: integrate the explicit adapter."""
import argparse
import json
from pathlib import Path
from .compiler import Compiler,WorldCache


def main():
    p=argparse.ArgumentParser(description='Compile a replay camera story offline')
    p.add_argument('story');p.add_argument('--samples',required=True);p.add_argument('--roster',required=True)
    p.add_argument('--output',required=True);p.add_argument('--max-gap',type=float,default=.61)
    a=p.parse_args();story=json.loads(Path(a.story).read_text(encoding='utf-8'))
    cache=WorldCache.load(a.samples,story['match_id'],a.roster,a.max_gap)
    compiled=Compiler(cache).compile(story)
    target=Path(a.output);target.parent.mkdir(parents=True,exist_ok=True)
    target.write_text(json.dumps(compiled,indent=2),encoding='utf-8')
    print(json.dumps({'output':str(target.resolve()),'takes':len(compiled['shots']),
                      'coverage_samples':sum(len(s['coverage']) for s in compiled['shots']),
                      'warnings':[w for s in compiled['shots'] for w in s['warnings']]}))


if __name__=='__main__':main()
