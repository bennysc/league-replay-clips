"""Tight standard-angle gameplay frames against actual available HUD space."""
import math
from replay_camera import Compiler, CompileError
from replay_camera.compiler import sample_times


def frustum_pose(rows, height, rect, pitch=56, fov=40):
    """Intersect exact fixed-height perspective half-planes, no center padding.

    All body probes must lie inside one HUD-free rectangle. With yaw=0 the
    inequalities reduce to bounds on camera Z and two affine bounds on X.
    """
    left,top,right,bottom=rect
    sp,cp=math.sin(math.radians(pitch)),math.cos(math.radians(pitch))
    tan=math.tan(math.radians(fov/2))
    kl,kr=(left-.5)*2*tan*16/9,(right-.5)*2*tan*16/9
    kt,kb=(.5-top)*2*tan,(.5-bottom)*2*tan
    zlo,zhi,xlo,xhi=-math.inf,math.inf,-math.inf,math.inf
    for p,h,r in rows:
        for dy in (0,h):
            for dx in (-r,r):
                for dz in (-r,r):
                    x,y,z=p['x']+dx,p['y']+dy,p['z']+dz
                    depth=-sp*(y-height)+cp*z
                    up=cp*(y-height)+sp*z
                    zlo=max(zlo,(kt*depth-up)/(-sp+kt*cp))
                    zhi=min(zhi,(up-kb*depth)/(sp-kb*cp),(depth-1)/cp)
                    xlo=max(xlo,x-kr*depth)
                    xhi=min(xhi,x-kl*depth)
    zhi=min(zhi,(xhi-xlo)/((kr-kl)*cp))
    if zlo>zhi:return None
    z=(zlo+zhi)/2
    x=(xlo+kr*cp*z+xhi+kl*cp*z)/2
    return {'cameraPosition':{'x':x,'y':height,'z':z},'cameraRotation':{'x':0,'y':pitch,'z':0},'fieldOfView':fov}


def fit_gameplay(world,story,ids):
    shot=story['shots'][0]
    # Two held scales are allowed. Source-time curves join them; no continuous
    # zoom or camera tracking runs during a held frame.
    safe=[.08,.10,.92,.96]
    story.setdefault('policy',{})['safe_rect']=safe
    c=Compiler(world);c.body_envelopes=story.get('body_envelopes',[])
    c.action_line=None;c._local_cache={}
    c.policy={'safe_rect':safe,'aspect':16/9,'validation_step':.1}
    sets=[c.frame_subjects(shot,f,ids) for f in shot['frames']]
    windows=[]
    for i,f in enumerate(shot['frames']):
        rows=[]
        times=set(sample_times(f['at'],f['hold_until'],.1))
        times.update(t for t in world.times if f['at']<=t<=f['hold_until'])
        for t in sorted(times):
            required=c.required_at(shot,t,sets[i])
            deaths=[e for e in shot.get('settle_events',[]) if e.get('kind')=='death' and e['at']<=t<=e['hold_until']]
            required=list(dict.fromkeys([*required,*(str(e['participant_id']) for e in deaths)]))
            data=world.at(t,required)
            for pid,p in data['positions'].items():
                if data['dead'][pid]:
                    death=next((e for e in deaths if str(e['participant_id'])==pid),None)
                    if death is None:continue
                    p=world.at(death['at']-.1,[pid])['positions'][pid]
                spec=c.body_geometry(pid,t)
                rows.append(({**p,'y':p['y']+spec['y_offset']},spec['height']+80,spec['radius']))
        # The compiler checks the union cast at both ends of a move. Fit those
        # same boundary probes, including a subject introduced by the next
        # frame; padding a hold-only pose cannot correct its lateral center.
        boundaries=[]
        if i:boundaries.append((f['at'],list(dict.fromkeys(sets[i-1]+sets[i]))))
        if i<len(shot['moves']):boundaries.append((f['hold_until'],list(dict.fromkeys(sets[i]+sets[i+1]))))
        for t,explicit in boundaries:
            required=c.required_at(shot,t,explicit)
            data=world.at(t,required)
            for pid,p in data['positions'].items():
                if data['dead'][pid]:continue
                spec=c.body_geometry(pid,t)
                rows.append(({**p,'y':p['y']+spec['y_offset']},spec['height']+80,spec['radius']))
        windows.append(rows)
    # Left of the minimap, or above it. Side roster and score panels have only
    # a small explicit gutter; no arbitrary central-content box is imposed.
    rects=[[.08,.10,.825,.96],[.08,.10,.92,.765]]
    minima=[]
    for rows in windows:
        for height in range(1400,9001,40):
            if any(frustum_pose(rows,height,r) for r in rects):
                minima.append(height);break
        else:raise ValueError('Local gameplay group cannot fit within supported camera scales')
    # Quantize to near/far levels, avoiding a unique zoom for every reframe.
    far=max(minima)
    options=sorted(set(minima))
    near=min(options,key=lambda level:sum((f['hold_until']-f['at'])*(level if minimum<=level else far) for f,minimum in zip(shot['frames'],minima)))
    for padding in range(0,1001,40):
        valid=True
        for i,(f,rows) in enumerate(zip(shot['frames'],windows)):
            height=(near if minima[i]<=near else far)+padding
            candidates=[frustum_pose(rows,height,r) for r in rects]
            pose=next((p for p in candidates if p),None)
            if pose is None:valid=False;break
            f['pose']=pose
        if not valid:continue
        # Validate only actors actually required at each point of the move.
        # Requiring both endpoints to see the whole future chase caused the
        # original unnecessary zoom-out.
        for i,move in enumerate(shot['moves']):
            explicit=list(dict.fromkeys(sets[i]+sets[i+1]))
            for t in sample_times(move['start'],move['end'],1/240):
                required=c.required_at(shot,t,explicit)
                pose=c.move_pose(move,shot['frames'][i]['pose'],shot['frames'][i+1]['pose'],t)
                rows,_=c.check_pose(world.at(t,required),required,pose,'gameplay')
                if not all(r['inside_safe_frame'] for r in rows):valid=False;break
            if not valid:break
        if valid:
            try:Compiler(world).compile(story)
            except CompileError as error:
                if 'cropped/HUD-covered' in str(error) or 'no feasible held framing' in str(error):continue
                raise
            return
    raise ValueError('Tight gameplay move crops local participants; add a held reframe before widening further')
