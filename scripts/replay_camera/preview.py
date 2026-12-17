"""Write an offline schematic contact sheet. This is not game footage."""
import html
from pathlib import Path


def write_review(compiled,path):
    cards=[]
    for shot in compiled['shots']:
        rows=shot['coverage'];indexes=sorted(set([0,len(rows)//2,len(rows)-1]))
        figures=[]
        for index in indexes:
            row=rows[index];marks=[]
            for subject in row['subjects']:
                box=subject['box']
                if not box:continue
                x,y,r,b=box;color='#73e0c5' if subject['inside_safe_frame'] else '#ff7676'
                label=html.escape(subject['riot_id'])
                marks.append(f'<rect x="{x*960}" y="{y*540}" width="{(r-x)*960}" height="{(b-y)*540}" fill="{color}" fill-opacity=".12" stroke="{color}"/><text x="{x*960}" y="{y*540-5}" fill="{color}" font-size="13">{label}</text>')
            figures.append(f'<figure><svg viewBox="0 0 960 540"><rect width="960" height="540" fill="#101826"/><path d="M320 0V540M640 0V540M0 180H960M0 360H960" stroke="#344153" stroke-dasharray="6 8"/>{"".join(marks)}</svg><figcaption>Game {row["time"]:.3f}s · projected body bounds</figcaption></figure>')
        cards.append(f'<section><h2>{html.escape(shot["id"])}</h2><p>{shot["mode"]} · {shot["expected_output_seconds"]:.2f}s output · {len(shot["moves"])} move(s) · cut angle {shot.get("cut_from_previous_degrees",0):.1f}°</p><div class="frames">{"".join(figures)}</div><p>{html.escape(" ".join(shot["warnings"]))}</p></section>')
    document='''<!doctype html><meta charset="utf-8"><title>Replay camera plan review</title>
<style>body{font:15px system-ui;color:#dce4ef;background:#080e17;margin:32px}h1{font-size:26px}h2{font-size:20px}.frames{display:grid;grid-template-columns:repeat(3,1fr);gap:16px}figure{margin:0}svg{width:100%;border:1px solid #344153}figcaption,p{color:#a8b5c7}section{margin-top:36px}@media(max-width:1000px){.frames{grid-template-columns:1fr}}</style>
<h1>Offline camera plan · schematic coverage</h1><p>Rectangles represent conservative projected bodies from cached world positions. This is NOT rendered game imagery. Terrain, spell occlusion, model silhouettes, graphics, depth, and player nametags still require recorded preview review.</p>'''+''.join(cards)
    Path(path).write_text(document,encoding='utf-8')
