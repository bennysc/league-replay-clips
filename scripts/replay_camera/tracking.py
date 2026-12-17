"""Offline fixed-angle subject rigs. All response times are source GAME seconds."""
import bisect
import copy
import math
from .geometry import xyz, obj, sub, length, project, pose_for_subject, lerp, body_box


def foreground_overlap(c,d,pose,subject_id,occluders,depth_margin=0):
    """Union of foreground actor boxes over target box; NOT mesh occlusion."""
    pid=str(subject_id);aspect=c.policy['aspect']
    target_center=project(c.body_anchor(d,pid),pose,aspect)
    spec=c.body_geometry(pid,d['time'])
    target=body_box(c.body_anchor(d,pid,0),pose,spec['height'],spec['radius'],aspect)
    if target is None or target_center is None:
        return {'fraction':1.0,'foreground_actors':[], 'target_box':target,
                'status':'target projection unavailable','proxy_only':True}
    area=(target[2]-target[0])*(target[3]-target[1]);rectangles=[];actors=[]
    for other in dict.fromkeys(map(str,occluders)):
        if other==pid or d['dead'][other]:continue
        center=project(c.body_anchor(d,other),pose,aspect)
        if center is None or center[2]>=target_center[2]-depth_margin:continue
        shape=c.body_geometry(other,d['time'])
        box=body_box(c.body_anchor(d,other,0),pose,shape['height'],shape['radius'],aspect)
        if box is None:
            # A foreground envelope crossing the near plane has no finite box;
            # conservatively reject rather than claim it cannot obstruct.
            intersection=target
        else:intersection=(max(target[0],box[0]),max(target[1],box[1]),min(target[2],box[2]),min(target[3],box[3]))
        if intersection[2]<=intersection[0] or intersection[3]<=intersection[1]:continue
        rectangles.append(intersection)
        actors.append({'participant_id':int(other),'body_center_depth':center[2],
            'target_depth':target_center[2],'box':box,
            'target_fraction':(intersection[2]-intersection[0])*(intersection[3]-intersection[1])/max(area,1e-12)})
    # Exact union of axis-aligned proxy rectangles, avoiding double-counting.
    covered=0;xs=sorted(set(x for r in rectangles for x in (r[0],r[2])))
    for left,right in zip(xs,xs[1:]):
        intervals=sorted((r[1],r[3]) for r in rectangles if r[0]<right and r[2]>left)
        merged=[]
        for low,high in intervals:
            if merged and low<=merged[-1][1]:merged[-1][1]=max(merged[-1][1],high)
            else:merged.append([low,high])
        covered+=(right-left)*sum(high-low for low,high in merged)
    return {'fraction':min(1,covered/max(area,1e-12)), 'foreground_actors':actors,
        'target_box':target,'target_body_center_depth':target_center[2],
        'depth_margin':depth_margin,'status':'projected body-box union','proxy_only':True}


def distance_pose(anchor, screen, distance, mode, yaw, pitch, fov, aspect):
    """Convert spatial/ground distance to pose_for_subject's optical depth."""
    kr=(screen[0]-.5)*2*math.tan(math.radians(fov)/2)*aspect
    ku=(.5-screen[1])*2*math.tan(math.radians(fov)/2)
    p=math.radians(pitch)
    denominator=(math.sqrt(1+kr*kr+ku*ku) if mode=='spatial' else
                 math.hypot(kr, math.cos(p)+ku*math.sin(p)))
    if mode not in ('spatial','ground') or denominator<1e-6:
        raise ValueError('Tracking distance mode/ground projection is invalid')
    return pose_for_subject(anchor,screen,distance/denominator,yaw,pitch,fov,aspect)


class TrackingRig:
    def __init__(self,c,s,f,ids,boundaries):
        self.c,self.s,self.f,self.ids=c,s,f,ids
        self.cfg=f['tracking'];self.pid=str(self.cfg.get('subject_id',s['hero']))
        self.start,self.end=f['at'],f['hold_until']
        r=self.cfg
        unsupported=[key for key in ('hero_height_range','eye_height','max_eye_pitch','max_target_overlap','min_target_height','heading') if key in f]
        if f.get('enforce_thirds'):unsupported.append('enforce_thirds')
        if unsupported or f.get('foreground')=='required':raise ValueError('Tracking rig replaces static framing constraints; unsupported fields: '+str(unsupported or ['foreground=required']))
        self.background=list(dict.fromkeys(map(str,r.get('background_subjects',[]))))
        self.occluders=list(dict.fromkeys(map(str,r.get('occluder_ids',[]))))
        if not 0<=r.get('max_occlusion',1)<=1 or r.get('occlusion_depth_margin',0)<0:
            raise ValueError('Tracking max_occlusion must be within0..1 and depth margin nonnegative')
        self.priorities=c._tracking_priorities
        self.band=r.get('center_band',[1/3,2/3]);self.screen_y=r.get('screen_y',.55)
        self.height=r.get('anchor_height',c.body_geometry(self.pid,self.start)['height']/2)
        self.mode=r.get('distance_mode','spatial')
        self.minimum=r['distance'];self.maximum=r.get('max_distance',self.minimum)
        self.fraction=r.get('min_background_fraction',.6)
        numeric=[self.minimum,self.maximum,self.fraction,self.height,self.screen_y,*self.band,
            *(r[k] for k in ('response_seconds','max_screen_speed','max_subject_speed','max_elevation_variation') if k in r)]
        if not all(math.isfinite(v) for v in numeric):raise ValueError('Tracking requires finite parameters')
        if s['mode']=='overhead':raise ValueError('Subject tracking is not permitted in fixed overhead mode')
        if not 0<self.minimum<=self.maximum or not 0<=self.fraction<=1:
            raise ValueError('Invalid tracking distance bounds/background fraction')
        if len(self.band)!=2 or not 0<self.band[0]<=self.band[1]<1 or not 0<self.screen_y<1:
            raise ValueError('Invalid tracking center band/screen_y')
        if r.get('response_seconds',.35)<=0 or r.get('max_screen_speed',.12)<0 or r.get('max_subject_speed',3000)<=0 or r.get('max_elevation_variation',120)<0:
            raise ValueError('Invalid tracking response/speed/elevation bounds')
        if r.get('on_subject_loss','freeze') not in ('freeze','error'):raise ValueError('Invalid tracking loss policy')
        if 'stop_at' in r and not self.start<=r['stop_at']<=self.end:raise ValueError('Tracking stop_at is outside frame')
        for p in self.priorities:
            if not s['start']<=p['start']<p['end']<=s['end']:raise ValueError('Tracking priority interval must lie within its shot')
            if p.get('hold_last_alive') and not p.get('provenance'):raise ValueError('Death-location priority needs provenance')
        for pid in [self.pid,*self.background,*self.occluders,*(str(p['participant_id']) for p in self.priorities)]:
            if pid not in c.world.roster:raise ValueError('Unknown tracking participant '+pid)
        camera=f.get('camera',{})
        if 'pose' in f:
            seed=f['pose'];rot=seed['cameraRotation']
            if abs(rot['z'])>1e-7:raise ValueError('Tracking seed must have zero roll')
            self.yaw,self.pitch,self.fov=rot['x'],rot['y'],seed['fieldOfView']
            anchor=self.anchor(c.world.at(self.start,[self.pid]))
            q=project(anchor,seed,c.policy['aspect'])
            if not q or not self.band[0]<=q[0]<=self.band[1]:raise ValueError('Tracking seed subject is outside center band')
            self.initial_x,self.screen_y=q[:2]
            delta=sub(xyz(anchor),xyz(seed['cameraPosition']))
            measured=length(delta) if self.mode=='spatial' else math.hypot(delta[0],delta[2])
            if abs(measured-self.minimum)>.1:raise ValueError('Tracking seed distance disagrees with declared distance')
        else:
            if not all(k in camera for k in ('yaw','pitch','fov')):raise ValueError('Tracking requires explicit camera yaw/pitch/fov or pose seed')
            self.yaw,self.pitch,self.fov=(camera[k] for k in ('yaw','pitch','fov'))
            self.initial_x=max(self.band[0],min(self.band[1],.5))
        if not all(math.isfinite(v) for v in (self.yaw,self.pitch,self.fov)):raise ValueError('Tracking camera must be finite')
        if not -80<self.pitch<80 or not 1<self.fov<175:raise ValueError('Tracking requires an oblique/low valid camera')
        from .compiler import sample_times
        step=min(.05,c.policy['validation_step'])
        times=set(sample_times(self.start,self.end,step))
        times.update(t for t in c.world.times if self.start<=t<=self.end)
        times.update(t for p in self.priorities for t in (p['start'],p['end']) if self.start<=t<=self.end)
        times.update(t for e in c.body_envelopes for b in (e['start'],e['end']) for t in (b-1e-7,b) if self.start<=t<=self.end)
        if 'stop_at' in r:times.add(r['stop_at'])
        self.times=sorted(times);self.boundaries=boundaries
        self.last_alive={}
        for p in self.priorities:
            if p.get('hold_last_alive'):
                pid=str(p['participant_id'])
                self.last_alive[pid]=[(d['time'],d['positions'][pid]) for d in c.world.samples
                                      if pid in d['positions'] and not d['dead'][pid]]
        self.frozen_root=None;self.stop=None
        candidates=[self.minimum+(self.maximum-self.minimum)*i/max(1,math.ceil((self.maximum-self.minimum)/100))
                    for i in range(max(1,math.ceil((self.maximum-self.minimum)/100))+1)]
        last_error=''
        for distance in dict.fromkeys(candidates):
            try:
                self.build(distance)
                return
            except ValueError as error:last_error=str(error)
        raise ValueError(f'Tracking {f["id"]} infeasible within constant distance {self.minimum}..{self.maximum}: {last_error}; author another heading/interval or wider bound, no automatic overhead fallback')

    def anchor(self,d):
        p=dict(d['positions'][self.pid]);p['y']+=self.height;return p

    def data(self,t,extra=(),base=None):
        required=list(dict.fromkeys([*self.c.required_at(self.s,t,self.ids if base is None else base),*([self.pid] if base is None else []),*map(str,extra),
            *(str(p['participant_id']) for p in self.priorities if p['start']<=t<=p['end'])]))
        d=self.c.world.at(t,list(dict.fromkeys([*required,self.pid,*self.background,*self.occluders])))
        proxies=[]
        for p in self.priorities:
            pid=str(p['participant_id'])
            if p['start']<=t<=p['end'] and p.get('hold_last_alive') and d['dead'][pid]:
                rows=[row for row in self.last_alive[pid] if row[0]<=t]
                if not rows:raise ValueError('No last living position for priority '+pid)
                d['positions'][pid]=dict(rows[-1][1]);d['dead'][pid]=False
                proxies.append({'participant_id':int(pid),'last_alive_sample':rows[-1][0],
                    'meaning':'conservative death-location proxy, not observed corpse/animation bounds'})
        if self.frozen_root is not None and self.stop and self.stop['at']<=t<=self.end:
            d['positions'][self.pid]=dict(self.frozen_root);d['dead'][self.pid]=False
        return d,required,proxies

    def check(self,t,pose,extra=(),base=None,center=True):
        d,required,proxies=self.data(t,extra,base)
        rows,line=self.c.check_pose(d,required,pose,self.s['mode'])
        if not line or not all(x['inside_safe_frame'] for x in rows):raise ValueError(f'Mandatory subject/action-line coverage fails at {t:.3f}')
        if center:
            layout_ok,_=self.c.layout(d,required,rows,pose,self.f)
            if not layout_ok:raise ValueError(f'Tracking screen layout fails at {t:.3f}')
        bg,_=self.c.check_pose(d,self.background,pose,self.s['mode'])
        visible=[x['participant_id'] for x in bg if x['inside_safe_frame']]
        if len(visible)+1e-7<self.fraction*len(bg):raise ValueError(f'Background fraction fails at {t:.3f}')
        q=project(self.c.body_anchor(d,self.pid),pose,self.c.policy['aspect']) if self.pid in d['positions'] else None
        if center and (not self.stop or t<self.stop['at']) and (not q or not self.band[0]-1e-6<=q[0]<=self.band[1]+1e-6):
            raise ValueError(f'Tracked body center outside center band at {t:.3f}')
        overlap=None
        if 'max_occlusion' in self.cfg:
            overlap=foreground_overlap(self.c,d,pose,self.pid,
                [*required,*self.background,*self.occluders],self.cfg.get('occlusion_depth_margin',0))
            if overlap['fraction']>self.cfg['max_occlusion']+1e-7:
                blockers=[a['participant_id'] for a in overlap['foreground_actors']]
                raise ValueError(f'Tracking foreground overlap {overlap["fraction"]:.3f} exceeds max_occlusion at {t:.3f}; blockers {blockers}')
        return {'time':t,'subjects':rows,'action_line_ok':line,'tracking':{
            'subject_id':int(self.pid),'body_center_screen':list(q[:2]) if q else None,
            'visible_background':visible,'eligible_background':[x['participant_id'] for x in bg],
            'background_fraction':len(visible)/len(bg) if bg else 1,'death_location_proxies':proxies,
            'foreground_overlap_proxy':overlap,
            'state':'frozen' if self.stop and t>=self.stop['at'] else 'tracking'}}

    def build(self,distance):
        self.poses=[];self.stop=None;self.frozen_root=None;self.evidence=[]
        previous=None;x=self.initial_x;offsets=[]
        for t in self.times:
            raw=self.c.world.at(t,[self.pid]);root=raw['positions'][self.pid]
            reason=None
            if raw['dead'][self.pid]:reason='tracked subject dead'
            if not reason and previous and length(sub(xyz(root),xyz(previous[1])))/(t-previous[0])>self.cfg.get('max_subject_speed',3000):reason='root relocation exceeds max_subject_speed'
            authored='stop_at' in self.cfg and t>=self.cfg['stop_at']
            if not self.stop and (reason or authored):
                if not previous:raise ValueError('Tracking starts with unavailable subject')
                if reason and self.cfg.get('on_subject_loss','freeze')=='error':raise ValueError(reason)
                self.stop={'at':t,'reason':reason or 'authored stop_at'}
                self.frozen_root=dict(previous[1]) if reason else dict(root)
                if reason:pose=copy.deepcopy(self.poses[-1])
                else:pose=distance_pose(self.anchor(raw),(x,self.screen_y),distance,self.mode,self.yaw,self.pitch,self.fov,self.c.policy['aspect'])
            elif self.stop:pose=copy.deepcopy(self.poses[-1])
            else:
                d,required,_=self.data(t)
                anchor=self.anchor(d)
                probe=distance_pose(anchor,(x,self.screen_y),distance,self.mode,self.yaw,self.pitch,self.fov,self.c.policy['aspect'])
                points=[project(self.c.body_anchor(d,pid),probe,self.c.policy['aspect']) for pid in dict.fromkeys([*required,*self.background]) if not d['dead'][pid]]
                xs=[q[0] for q in points if q]
                target=max(self.band[0],min(self.band[1],x+.5-(min(xs)+max(xs))/2)) if xs else x
                desired=x;cap=0
                if previous:
                    dt=t-previous[0];delta=(target-x)*(1-math.exp(-dt/self.cfg.get('response_seconds',.35)))
                    cap=self.cfg.get('max_screen_speed',.12)*dt;desired=x+max(-cap,min(cap,delta))
                # Optional cast balance must not force a wider distance when the
                # preceding feasible anchor still covers mandatory actors and quota.
                candidates=[desired,x,max(self.band[0],x-cap),min(self.band[1],x+cap)]
                last_error=None
                for candidate in dict.fromkeys(candidates):
                    candidate_pose=distance_pose(anchor,(candidate,self.screen_y),distance,self.mode,self.yaw,self.pitch,self.fov,self.c.policy['aspect'])
                    try:self.check(t,candidate_pose)
                    except ValueError as error:last_error=error;continue
                    x=candidate;pose=candidate_pose;break
                else:raise last_error
                offsets.append(pose['cameraPosition']['y']-anchor['y'])
            self.poses.append(pose)
            extras=[pid for bt,bids in self.boundaries if abs(bt-t)<1e-7 for pid in bids]
            self.evidence.append(self.check(t,pose,extras))
            previous=(t,root)
        if offsets and max(offsets)-min(offsets)>self.cfg.get('max_elevation_variation',120)+1e-6:raise ValueError('Tracking relative elevation variation exceeds bound')
        if 'pose' in self.f and distance!=self.minimum:raise ValueError('Seed pose cannot widen silently; remove seed or author a reframe')
        midpoint_errors=[]
        for a,b in zip(self.times,self.times[1:]):
            t=(a+b)/2;pose=self.at(t);self.check(t,pose)
            if not self.stop or t<self.stop['at']:
                delta=sub(xyz(self.anchor(self.c.world.at(t,[self.pid]))),xyz(pose['cameraPosition']))
                measured=length(delta) if self.mode=='spatial' else math.hypot(delta[0],delta[2])
                midpoint_errors.append(abs(measured-distance))
        self.distance=distance
        self.report={'id':self.f['id'],'kind':'subject_tracking','subject_id':int(self.pid),
            'resolved_distance':distance,'distance_mode':self.mode,'requested_distance':self.minimum,
            'max_sampled_interpolation_distance_error':max(midpoint_errors,default=0),
            'constant_distance':True,'fixed_yaw':self.yaw,'fixed_pitch':self.pitch,'fixed_fov':self.fov,
            'center_band':self.band,'stop':self.stop,'foreground_preference_met':None,
            'foreground_evaluated':False,'relative_elevation_range':max(offsets)-min(offsets) if offsets else 0,
            'timing_units':'source game seconds; independent of capture speed',
            'evidence':self.evidence,'limitations':'Sampled conservative boxes only; no terrain/FX occlusion proof. Death proxies are last observed living roots. Native linear interpolation approximates the rig between keys.'}

    def at(self,t):
        ix=bisect.bisect_left(self.times,t)
        if ix==0:return copy.deepcopy(self.poses[0])
        if ix>=len(self.times):return copy.deepcopy(self.poses[-1])
        a,b=self.poses[ix-1:ix+1];u=(t-self.times[ix-1])/(self.times[ix]-self.times[ix-1])
        return {**copy.deepcopy(a),'cameraPosition':obj(lerp(xyz(a['cameraPosition']),xyz(b['cameraPosition']),u))}
