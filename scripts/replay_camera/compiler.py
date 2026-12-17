"""Compile semantic frames -> brief moves -> holds -> separate cut takes.

This is geometric preflight, not a claim of rendered visibility. Terrain,
spell occlusion, actual name labels and SDR/max quality need pixel/runtime QA.
"""
import bisect
import copy
import json
import math
from pathlib import Path
from .geometry import *
from .curves import move_progress, validate_move_curves, describe_move_curves


class CompileError(ValueError): pass


class WorldCache:
    TRANSITION_POLICY = 'Hold the earlier sampled position and dead flag across a death/respawn interval; snap both at the later sample. Exact event time is unknown.'

    def __init__(self, samples, roster, max_gap=.61):
        normalized=[]
        for source in samples:
            row=copy.deepcopy(source)
            if 'actual_time' in row:
                # Actual paused game time after hydration is the geometry timestamp.
                # File names and requested seek times remain diagnostic identifiers.
                row.setdefault('requested_time',row.get('time',row['actual_time']))
                row['time']=float(row['actual_time'])
                row['time_provenance']='actual_hydrated_time'
            else:
                row.setdefault('requested_time',row['time'])
                row['time_provenance']='legacy_requested_time'
            if not math.isfinite(row['time']):raise CompileError('Non-finite sample time')
            normalized.append(row)
        self.samples = sorted(normalized, key=lambda d:d['time'])
        if not self.samples: raise CompileError('No world samples')
        self.times = [d['time'] for d in self.samples]
        if len(set(self.times)) != len(self.times): raise CompileError('Duplicate sample timestamps')
        self.roster = {str(k):v for k,v in roster.items()}
        self.max_gap = max_gap
        for d in self.samples:
            for pid, ident in d.get('identities', {}).items():
                if str(pid) not in self.roster or ident['riot_id'] != self.roster[str(pid)]['riot_id']:
                    raise CompileError('Identity mismatch in cached samples: '+str(pid))
        self.discrete_transitions=[]
        for a,b in zip(self.samples,self.samples[1:]):
            for pid in self.roster:
                if pid in a['dead'] and pid in b['dead'] and a['dead'][pid]!=b['dead'][pid]:
                    self.discrete_transitions.append({'participant_id':int(pid),'from_dead':a['dead'][pid],
                        'to_dead':b['dead'][pid],'earlier_sample_time':a['time'],'later_sample_time':b['time'],
                        'approximated_change_time':b['time'],'exact_event_time_known':False})

    @classmethod
    def load(cls, directory, match_id, roster_file, max_gap=.61):
        roster = json.loads(Path(roster_file).read_text(encoding='utf-8'))[match_id]
        samples = [json.loads(f.read_text(encoding='utf-8')) for f in Path(directory).glob(match_id+'-*.json')]
        return cls(samples, roster, max_gap)

    def at(self, t, ids):
        ids = [str(x) for x in ids]
        ix = bisect.bisect_left(self.times, t)
        if ix < len(self.times) and abs(self.times[ix]-t)<1e-7:
            a = b = self.samples[ix]
        elif ix == 0 or ix == len(self.times):
            raise CompileError(f'No samples bracketing {t:.3f}')
        else:
            a,b = self.samples[ix-1:ix+1]
            if b['time']-a['time']>self.max_gap:
                raise CompileError(f'World sample gap {a["time"]:.3f}..{b["time"]:.3f}; resample')
        u = 0 if a is b else (t-a['time'])/(b['time']-a['time'])
        out = {'time':t,'positions':{},'dead':{},'discrete_transition_approximations':[]}
        for pid in ids:
            if pid not in self.roster: raise CompileError('Unknown participant ID '+pid)
            if pid not in a['positions'] or pid not in b['positions']:
                raise CompileError(f'Missing participant {pid} near {t:.3f}; cannot certify coverage')
            if a['dead'][pid]!=b['dead'][pid]:
                # A death may relocate the actor root to base before respawn.
                # Interpolating that discontinuity invents a living flight across
                # the map. Keep geometry and state together at the earlier sample
                # until the later observation; this also prevents respawn travel.
                source=a if u<1 else b
                out['positions'][pid]=dict(source['positions'][pid])
                out['dead'][pid]=source['dead'][pid]
                out['discrete_transition_approximations'].append({'participant_id':int(pid),
                    'from_dead':a['dead'][pid],'to_dead':b['dead'][pid],
                    'earlier_sample_time':a['time'],'later_sample_time':b['time'],
                    'approximated_change_time':b['time'],'exact_event_time_known':False})
            else:
                out['positions'][pid] = obj(lerp(xyz(a['positions'][pid]),xyz(b['positions'][pid]),u))
                out['dead'][pid] = a['dead'][pid]
        return out

    def selection_name(self, participant_id):
        row = self.roster[str(participant_id)]
        name = row['name']
        if sum(r['name'].casefold()==name.casefold() for r in self.roster.values()) != 1:
            raise CompileError('API selectionName is ambiguous without a tag: '+name)
        return name


def sample_times(start,end,step):
    n=max(1,math.ceil((end-start)/step))
    return [start+(end-start)*i/n for i in range(n+1)]


def hud(mode,labels='native'):
    gameplay=mode=='gameplay'
    if labels not in ['native','none']:raise CompileError('Unknown label policy')
    if gameplay and labels!='native':raise CompileError('Gameplay must retain native player health bars')
    return {'cameraMode':'fps','cameraAttached':False,'cameraMoveSpeed':0,'cameraLookSpeed':0,
            'cameraLockX':False,'cameraLockY':False,'cameraLockZ':False,
            'selectionName':'','nearClip':20,'farClip':24250,'navGridOffset':0,
            'fogOfWar':False,'characters':True,'champions':True,'minions':True,
            'particles':True,'environment':True,'simulateAllParticlesWhileOffScreen':True,
            'depthOfFieldEnabled':False,'depthOfFieldDebug':False,'healthBarChampions':labels=='native',
            'healthBarMinions':gameplay,'healthBarStructures':gameplay,
            'healthBarPets':False,'healthBarWards':False,'floatingText':gameplay,
            'interfaceAll':gameplay,'interfaceReplay':False,'interfaceTimeline':False,
            'interfaceScore':True,'interfaceScoreboard':False,'interfaceFrames':True,
            'interfaceMinimap':True,'interfaceAnnounce':True,'interfaceKillCallouts':True,
            'interfaceNeutralTimers':gameplay,'interfaceChat':False,'interfaceTarget':False,
            'outlineSelect':False,'outlineHover':False}


class Compiler:
    def __init__(self, world): self.world = world

    def compile(self, story):
        self.story = copy.deepcopy(story)
        self._local_cache={}
        if story.get('version') != 1: raise CompileError('Unsupported story version')
        self.policy = {'min_cut_degrees':35,'max_cut_degrees':90,'max_cut_yaw_degrees':90,
                       'max_move_seconds':1.4,'min_hold_seconds':.5,'min_shot_output_seconds':0,
                       'validation_step':.1,'keyframe_step':1/60,'third_tolerance':.13,
                       'safe_rect':[.065,.075,.935,.925], 'aspect':16/9,
                       'overhead_levels':[3000,4500], 'overhead_fov':48, **story.get('policy',{})}
        p=self.policy
        if not 0<=p['min_cut_degrees']<=p['max_cut_degrees']<=180 or not 0<=p['max_cut_yaw_degrees']<=180:
            raise CompileError('Cut limits require 0 <= minimum <= optical maximum <=180 and yaw maximum within0..180')
        if p['min_shot_output_seconds']<0:raise CompileError('Minimum shot output duration cannot be negative')
        self.body_envelopes=story.get('body_envelopes',[])
        for index,envelope in enumerate(self.body_envelopes):
            if str(envelope['participant_id']) not in self.world.roster:raise CompileError('Unknown body-envelope participant')
            if envelope['end']<=envelope['start'] or envelope['height']<=0 or envelope['radius']<0:
                raise CompileError('Invalid body-envelope interval/geometry')
            if not envelope.get('provenance'):raise CompileError('Body-envelope override needs explicit provenance')
            for previous in self.body_envelopes[:index]:
                if previous['participant_id']==envelope['participant_id'] and max(previous['start'],envelope['start'])<min(previous['end'],envelope['end']):
                    raise CompileError('Overlapping body-envelope overrides are ambiguous')
        if p['validation_step']<=0 or p['keyframe_step']<=0: raise CompileError('Sampling steps must be positive')
        if abs(p['aspect']-2560/1440)>1e-9:raise CompileError('Projection aspect must match 2560x1440 output')
        if not 1<=len(set(p['overhead_levels']))<=2: raise CompileError('Overhead permits one or two fixed levels per clip')
        self.action_line = None
        if story.get('action_line'):
            line=story['action_line'];d=self.world.at(line['at'],line['players'])
            a,b=(d['positions'][str(i)] for i in line['players'])
            if math.hypot(a['x']-b['x'],a['z']-b['z'])<10: raise CompileError('Action line is degenerate')
            if line['side'] not in [-1,1]: raise CompileError('Action line side must be -1 or +1')
            self.action_line=(a,b,line['side'])
        shots=[]
        for source in story['shots']:
            shot=self.compile_shot(source)
            if shots:
                if source.get('join')!='cut': raise CompileError('Every following shot must declare join=cut')
                degrees=angle(shots[-1]['last_pose'],shot['first_pose'])
                yaw_a=shots[-1]['last_pose']['cameraRotation']['x'];yaw_b=shot['first_pose']['cameraRotation']['x']
                yaw_degrees=abs((yaw_b-yaw_a+180)%360-180)
                if yaw_degrees>p['max_cut_yaw_degrees']+1e-6 or degrees>p['max_cut_degrees']+1e-6:
                    raise CompileError(f'Direct cut too large: {shots[-1]["id"]} -> {shot["id"]}: yaw {yaw_degrees:.1f}, optical {degrees:.1f} degrees; use a visible arc/pan within a shot')
                if degrees+1e-6<p['min_cut_degrees']:
                    raise CompileError(f'Jump cut: {shots[-1]["id"]} -> {shot["id"]}: {degrees:.1f} degrees')
                shot['cut_from_previous_degrees']=degrees
                shot['cut_from_previous_optical_degrees']=degrees
                shot['cut_from_previous_yaw_degrees']=yaw_degrees
                overlap_start=max(shots[-1]['start'],shot['start']);overlap_end=min(shots[-1]['end'],shot['end'])
                if overlap_end>overlap_start:
                    shot['source_overlap_with_previous']={'start':overlap_start,'end':overlap_end,
                        'source_seconds':overlap_end-overlap_start,'intent':'editorial replay of overlapping source time; outgoing event holds remain completed before the cut'}
            shots.append(shot)
        return {'version':1,'match_id':story['match_id'],'shots':shots,'policy':p,
                'action_line':story.get('action_line'),'output':{'width':2560,'height':1440,'fps':60,'color':'SDR BT.709'},
                'body_envelopes':self.body_envelopes,
                'sample_time_provenance':{'actual_hydrated_count':sum(d['time_provenance']=='actual_hydrated_time' for d in self.world.samples),
                    'legacy_requested_count':sum(d['time_provenance']=='legacy_requested_time' for d in self.world.samples),
                    'convention':'actual_time is authoritative when supplied; legacy time may precede hydrated transforms'},
                'state_transition_approximation':{'policy':self.world.TRANSITION_POLICY,
                    'intervals':[copy.deepcopy(r) for r in self.world.discrete_transitions
                        if any(r['earlier_sample_time']<=s['end'] and r['later_sample_time']>=s['start'] for s in story['shots'])]},
                'certificate':'SAMPLED_GEOMETRY_ONLY',
                'limitations':['No terrain or spell occlusion model; render previews required.',
                               'Positions are linearly interpolated between cache samples; dashes/teleports need denser samples.',
                               'Native health-bar player-name setting must be verified in pixels.',
                               'No claim of full frame-rate uniqueness or maximum graphics from the camera API.']}

    def local_ids(self,s,start,end):
        """Complete-roster scan over one hold/move, never confuse absent with distant."""
        key=(id(s),start,end)
        if key in self._local_cache:return self._local_cache[key]
        ids=[];all_ids=list(self.world.roster)
        seeds=list(dict.fromkeys([str(s['hero']),*map(str,s['subjects']),*map(str,s.get('local_centers',[]))]))
        times=set(sample_times(start,end,self.policy['validation_step']))
        times.update(t for t in self.world.times if start<=t<=end)
        for t in sorted(times):
            d=self.world.at(t,all_ids)
            for pid,point in d['positions'].items():
                if not d['dead'][pid] and any(not d['dead'][seed] and math.hypot(point['x']-d['positions'][seed]['x'],point['z']-d['positions'][seed]['z'])<=s.get('local_radius',2400) for seed in seeds):
                    if pid not in ids:ids.append(pid)
        self._local_cache[key]=ids
        return ids

    def subjects(self,s):
        ids=list(dict.fromkeys([str(s['hero']),*map(str,s['subjects']),
                               *(str(i) for f in s['frames'] for i in f.get('include',[]))]))
        for f in s['frames']:
            if 'tracking' in f:
                r=f['tracking'];ids=list(dict.fromkeys([*ids,str(r.get('subject_id',s['hero'])),
                    *map(str,r.get('background_subjects',[])),*map(str,r.get('occluder_ids',[])),*(str(p['participant_id']) for p in r.get('priority_subjects',[]))]))
        if s.get('scope','explicit')=='all_local':
            ids=list(dict.fromkeys([*ids,*self.local_ids(s,s['start'],s['end'])]))
        return ids

    def frame_subjects(self,s,frame,all_ids):
        required=[str(s['hero']),*map(str,s['subjects']),*map(str,frame.get('include',[]))]
        if 'tracking' in frame:required.append(str(frame['tracking'].get('subject_id',s['hero'])))
        if s.get('scope')=='all_local' and s.get('local_presence','per_hold')=='per_hold':
            required+=self.local_ids(s,frame['at'],frame['hold_until'])
        return list(dict.fromkeys(required))

    def required_at(self,s,t,explicit):
        if s.get('scope')=='all_local' and s.get('local_presence')=='per_time':
            return list(dict.fromkeys([*explicit,*self.local_ids(s,t,t)]))
        return explicit

    def local_presence_report(self,s,t,explicit,required):
        """Explain dynamic exclusions without confusing distant living with dead."""
        d=self.world.at(t,list(self.world.roster))
        centers=list(dict.fromkeys([str(s['hero']),*map(str,s['subjects']),*map(str,s.get('local_centers',[]))]))
        living_centers=[d['positions'][pid] for pid in centers if not d['dead'][pid]]
        distant=[];dead=[]
        for pid,point in d['positions'].items():
            if pid in required:continue
            if d['dead'][pid]:dead.append(int(pid));continue
            distances=[math.hypot(point['x']-center['x'],point['z']-center['z']) for center in living_centers]
            distant.append({'participant_id':int(pid),'nearest_living_center_distance':min(distances) if distances else None,
                'reason':'outside declared local_radius' if distances else 'no living declared local center'})
        return {'mode':'per_time','roster_participants_scanned':len(self.world.roster),
                'required_participants':[int(pid) for pid in required],'explicit_participants':[int(pid) for pid in explicit],
                'local_radius':s.get('local_radius',2400),'excluded_living_distant':distant,'excluded_dead':dead}

    def body_geometry(self,pid,t=None):
        row=self.world.roster[pid]
        # Sylas may be Shyvana dragon: original identity stays fixed; geometry is conservative.
        champ=row['original_champion'].lower().replace("'",'').replace(' ','')
        h,r={'shyvana':(380,170),'sylas':(380,170),'sion':(330,150),'chogath':(450,190)}.get(champ,(280,120))
        spec={'height':row.get('body_height',h),'radius':row.get('body_radius',r),'y_offset':0,
              'source':'uncalibrated_conservative_roster_bound'}
        if t is not None:
            for envelope in getattr(self,'body_envelopes',[]):
                if str(envelope['participant_id'])==pid and envelope['start']<=t<envelope['end']:
                    spec.update(height=envelope['height'],radius=envelope['radius'],y_offset=envelope.get('y_offset',0),source='authored_time_bounded_envelope')
        return spec

    def body(self,pid,t=None):
        spec=self.body_geometry(pid,t);return spec['height'],spec['radius']

    def body_anchor(self,d,pid,fraction=.5):
        spec=self.body_geometry(pid,d.get('time'));point=dict(d['positions'][pid])
        point['y']+=spec['y_offset']+spec['height']*fraction
        return point

    def check_pose(self,d,ids,pose,mode):
        safe=self.policy['safe_rect'];rows=[]
        masks=[[0,0,1,.09],[0,.13,.075,.8],[.925,.13,1,.8],[.83,.77,1,1]] if mode=='gameplay' else []
        for pid in ids:
            if d['dead'][pid]:continue
            spec=self.body_geometry(pid,d.get('time'));h,r=spec['height'],spec['radius']
            box=body_box(self.body_anchor(d,pid,0),pose,h,r,self.policy['aspect'])
            valid=box is not None and box[0]>=safe[0] and box[1]>=safe[1] and box[2]<=safe[2] and box[3]<=safe[3]
            if valid: valid=not any(intersects(box,m) for m in masks)
            rows.append({'participant_id':int(pid),'riot_id':self.world.roster[pid]['riot_id'],
                         'box':box,'inside_safe_frame':valid,'body_envelope':spec,
                         'box_is_conservative_envelope_not_measured_silhouette':True})
        if self.action_line and mode!='overhead':
            a,b,side=self.action_line
            line_ok=side_of_line(pose['cameraPosition'],a,b)*side>1
        else:line_ok=True
        return rows,line_ok

    def composition(self,d,s,frame,pose):
        pid=str(s['hero']);point=self.body_anchor(d,pid)
        q=project(point,pose,self.policy['aspect'])
        target=frame.get('hero_screen',[.5,.58])
        thirds_ok=q is not None and min(abs(q[0]-1/3),abs(q[0]-2/3))<=self.policy['third_tolerance']
        target_ok=q is not None and abs(q[0]-target[0])<=self.policy['third_tolerance']
        depths=[]
        for other,origin in d['positions'].items():
            if other==pid or d['dead'][other]:continue
            body_center=self.body_anchor(d,other)
            projected=project(body_center,pose,self.policy['aspect'])
            if projected:depths.append(projected[2])
        foreground=bool(q and (not depths or q[2]<=min(depths)+1e-6))
        return {'hero_screen':list(q[:2]) if q else None,'requested_hero_screen':list(target),
                'on_third':thirds_ok,'at_requested_horizontal_position':target_ok,
                'thirds_enforced':frame.get('enforce_thirds',False),'foreground':foreground,
                'hero_body_center_depth':q[2] if q else None,
                'nearest_other_body_center_depth':min(depths) if depths else None,
                'foreground_definition':'hero body-center depth <= every other relevant living body-center depth'}

    def heading(self,s,frame,reference):
        """Resolve a camera heading; never claim it is an observed actor rotation."""
        heading=frame.get('heading',{})
        source=heading.get('source','explicit' if 'yaw' in frame.get('camera',{}) else 'action')
        if source=='explicit':return heading.get('degrees',frame.get('camera',{}).get('yaw',0)), 'explicit_camera_heading'
        hero=str(s['hero']);a=reference['positions'][hero]
        if source=='motion':
            t=min(frame['at']+.5,s['end']);other=self.world.at(t,[hero])['positions'][hero]
            dx,dz=other['x']-a['x'],other['z']-a['z']
            if math.hypot(dx,dz)>=20:return math.degrees(math.atan2(dx,dz)), 'inferred_travel_direction_not_actor_facing'
            # Stationary or very slow: use declared action target instead.
            source='action'
        if source=='action':
            target=heading.get('target')
            if target is None:raise CompileError('Action heading needs a target participant; motion is stationary or unspecified')
            b=self.world.at(frame['at'],[target])['positions'][str(target)]
            if math.hypot(b['x']-a['x'],b['z']-a['z'])<20:raise CompileError('Action heading is degenerate')
            return math.degrees(math.atan2(b['x']-a['x'],b['z']-a['z'])), 'inferred_hero_to_action_target_not_actor_facing'
        raise CompileError('Unknown heading source '+source)

    def layout(self,d,ids,rows,pose,frame):
        """Authored multiactor layout constraints apply to all cinematic angles."""
        boxes={str(row['participant_id']):row['box'] for row in rows if row['box']}
        if not boxes:
            aftermath=frame.get('empty_aftermath')
            allowed=bool(not rows and aftermath and aftermath['start']<=d['time']<=aftermath['end'])
            return allowed,{'group_center_x':None,'group_width':0,
                            'authored_empty_aftermath':allowed,
                            'scope':'No living required subjects; stationary pose holds on death locations. Native animation review required.' if allowed else None}
        left=min(b[0] for b in boxes.values());right=max(b[2] for b in boxes.values())
        report={'group_center_x':(left+right)/2,'group_width':right-left}
        if abs(report['group_center_x']-.5)>frame.get('max_group_center_offset',1):return False,report
        if report['group_width']<frame.get('min_group_width',0):return False,report
        for pid,zone in frame.get('screen_zones',{}).items():
            if str(pid) not in ids:raise CompileError('Screen-zone participant must be included in frame')
            if d['dead'][str(pid)]:continue
            q=project(self.body_anchor(d,str(pid)),pose,self.policy['aspect'])
            if not q or not zone[0]<=q[0]<=zone[2] or not zone[1]<=q[1]<=zone[3]:return False,report
        for pair in frame.get('separation_pairs',[]):
            a,b=str(pair['a']),str(pair['b'])
            if a not in ids or b not in ids:raise CompileError('Separation participants must be included in frame')
            if a not in boxes or b not in boxes:continue
            x,y=boxes[a],boxes[b]
            overlap=max(0,min(x[2],y[2])-max(x[0],y[0]))*max(0,min(x[3],y[3])-max(x[1],y[1]))
            area=min((x[2]-x[0])*(x[3]-x[1]),(y[2]-y[0])*(y[3]-y[1]))
            if overlap/max(1e-9,area)>pair.get('max_overlap',.3):return False,report
        return True,report

    def solve(self,s,frame,ids,boundary_requirements=None):
        if frame.get('view')=='first_person':
            raise CompileError('True champion first-person is unsupported; use near_player free camera')
        if 'actor_facing' in frame: raise CompileError('Replay API cannot set champion facing; camera yaw is separate')
        camera=frame.get('camera',{});mode=s['mode'];hero=str(s['hero'])
        if not 1<camera.get('fov',48)<175: raise CompileError('Invalid vertical field of view')
        composition=frame.get('composition','hero')
        if composition=='exchange' and str(frame.get('co_star')) not in ids:raise CompileError('Exchange requires a co_star in subjects')
        screen=frame.get('hero_screen',[.5,.58])
        if frame.get('enforce_thirds',False) and min(abs(screen[0]-1/3),abs(screen[0]-2/3))>.06:
            raise CompileError('enforce_thirds requires a requested hero position on a third')
        yaw=camera.get('yaw',0);pitch=camera.get('pitch',35);fov=camera.get('fov',48)
        if mode=='overhead':
            if yaw!=0 or pitch!=90: raise CompileError('Overhead uses fixed yaw=0, pitch=90')
            if fov!=self.policy['overhead_fov']:raise CompileError('Overhead FOV must be fixed for the whole clip')
            level=frame.get('zoom_level',0)
            if level not in range(len(self.policy['overhead_levels'])): raise CompileError('Unknown overhead zoom level')
        if frame.get('view')=='near_player' and camera.get('max_distance',5000)>1500:
            raise CompileError('near_player requires explicit max_distance <=1500; coverage may be infeasible')
        times=set(sample_times(frame['at'],frame['hold_until'],self.policy['validation_step']))
        times.update(t for t in self.world.times if frame['at']<=t<=frame['hold_until'])
        # A discrete authored animation envelope may change between cache/dense
        # samples. Check both sides, rather than accidentally skipping its peak.
        times.update(t for e in self.body_envelopes for boundary in [e['start'],e['end']]
                     for t in [boundary-1e-7,boundary] if frame['at']<=t<=frame['hold_until'])
        times=sorted(times)
        requirements=[(t,self.required_at(s,t,ids)) for t in times]
        requirements.extend((t,self.required_at(s,t,boundary_ids)) for t,boundary_ids in (boundary_requirements or []))
        window=[(self.world.at(t,check_ids),check_ids) for t,check_ids in requirements]
        reference=window[0][0];point=self.body_anchor(reference,hero)
        heading_provenance='explicit_camera_yaw'
        eye_level=frame.get('view') in ['eye_level_observer','over_shoulder']
        if eye_level:
            if mode=='overhead' or composition!='hero':raise CompileError('Eye-level presets require cinematic/gameplay hero framing')
            yaw,heading_provenance=self.heading(s,frame,reference)
            yaw+=frame.get('heading',{}).get('offset',0)
        if reference['dead'][hero]: raise CompileError('Hero is dead at frame start')
        if composition=='ensemble':
            alive=[v for k,v in reference['positions'].items() if not reference['dead'][k]]
            point={a:sum(v[a] for v in alive)/len(alive) for a in ['x','y','z']};point['y']+=150
            screen=[.5,.5]
        if mode=='overhead': distances=[self.policy['overhead_levels'][level]-point['y']]
        else:
            default_range=(350,1200) if frame.get('view')=='over_shoulder' else (600,1800) if eye_level else (600,6000)
            lo,hi=camera.get('min_distance',default_range[0]),camera.get('max_distance',default_range[1])
            if not 0<lo<=hi: raise CompileError('Invalid distance limits')
            distances=[lo+(hi-lo)*i/90 for i in range(91)]
        candidates=[]
        for distance in distances:
            if eye_level:
                eye_y=reference['positions'][hero]['y']+frame.get('eye_height',170)
                k=(screen[1]-.5)*2*math.tan(math.radians(fov/2))
                ratio=(eye_y-point['y'])/(distance*math.sqrt(1+k*k))
                if abs(ratio)>1:continue
                pitch=math.degrees(math.asin(ratio)-math.atan(k))
                if abs(pitch)>frame.get('max_eye_pitch',12):continue
            pose=copy.deepcopy(frame['pose']) if 'pose' in frame else pose_for_subject(point,screen,distance,yaw,pitch,fov,self.policy['aspect'])
            if pose['cameraRotation'].get('z',0)!=0:raise CompileError('Prototype projection requires roll=0')
            if frame.get('view')=='over_shoulder':
                action_forward=basis(yaw-frame.get('heading',{}).get('offset',0),0)[0]
                relative=sub(xyz(pose['cameraPosition']),xyz(reference['positions'][hero]))
                if dot(relative,action_forward)>-.5*self.body(hero,frame['at'])[0]:continue
            if eye_level and (abs(pose['cameraPosition']['y']-eye_y)>.1 or abs(pose['cameraRotation']['y'])>frame.get('max_eye_pitch',12)):
                raise CompileError('Explicit pose violates eye-height/pitch constraints')
            if mode=='overhead':
                r=pose['cameraRotation']
                if r!={'x':0,'y':90,'z':0} or abs(pose['cameraPosition']['y']-self.policy['overhead_levels'][level])>.01:
                    raise CompileError('Explicit overhead pose violates fixed orientation/level')
            valid=True;comps=[]
            for d,check_ids in window:
                rows,line_ok=self.check_pose(d,check_ids,pose,mode)
                comp=self.composition(d,s,frame,pose);comp['time']=d['time'];comps.append(comp)
                if not line_ok or not all(r['inside_safe_frame'] for r in rows):valid=False;break
                layout_ok,layout=self.layout(d,check_ids,rows,pose,frame);comp['layout']=layout
                if not layout_ok:valid=False;break
                scale=frame.get('hero_height_range',[.28,.65] if frame.get('view')=='over_shoulder' else [.18,.65] if eye_level else None)
                if scale:
                    hero_box=next((r['box'] for r in rows if str(r['participant_id'])==hero),None)
                    if hero_box is None or not scale[0]<=hero_box[3]-hero_box[1]<=scale[1]:valid=False;break
                if eye_level:
                    hero_box=next(r['box'] for r in rows if str(r['participant_id'])==hero)
                    for row in rows:
                        if str(row['participant_id'])==hero:continue
                        box=row['box'];overlap=max(0,min(box[2],hero_box[2])-max(box[0],hero_box[0]))*max(0,min(box[3],hero_box[3])-max(box[1],hero_box[1]))
                        fraction=overlap/max(1e-9,(box[2]-box[0])*(box[3]-box[1]))
                        if fraction>frame.get('max_target_overlap',.15) or box[3]-box[1]<frame.get('min_target_height',.07):valid=False;break
                    if not valid:break
                if frame.get('enforce_thirds',False) and not comp['on_third']:valid=False;break
                if composition=='exchange':
                    partner=self.body_anchor(d,str(frame['co_star']))
                    pq=project(partner,pose,self.policy['aspect']);hq=project(self.body_anchor(d,hero),pose,self.policy['aspect'])
                    if not comp['at_requested_horizontal_position'] or not pq or not hq or abs(pq[0]-(1-screen[0]))>.16 or max(pq[2],hq[2])/min(pq[2],hq[2])>1.25:valid=False;break
                if composition=='hero' and frame.get('foreground','preferred')=='required' and not comp['foreground']:valid=False;break
            if valid:
                # Prefer closer feasible framing, then foreground; honor the authored anchor.
                score=distance+(0 if all(c['foreground'] for c in comps) or composition!='hero' or frame.get('foreground')=='off' else 1200)
                candidates.append((score,pose,comps))
            if 'pose' in frame:break
        if not candidates:
            raise CompileError(f'{s["id"]}/{frame["id"]}: no feasible held framing; change angle, expand distance, split hold, or provide denser evidence')
        _,pose,comps=min(candidates,key=lambda x:x[0])
        return pose,{'frame_id':frame['id'],'composition':comps,
                     'foreground_preference_met':composition!='hero' or frame.get('foreground')=='off' or all(c['foreground'] for c in comps),
                     'foreground_requirement':frame.get('foreground','preferred') if composition=='hero' else 'not_applicable',
                     'heading_provenance':heading_provenance,
                     'authored_heading_offset':frame.get('heading',{}).get('offset',0),
                     'eye_height_is_model_approximation':eye_level}

    def move_pose(self,move,a,b,t):
        u=max(0,min(1,(t-move['start'])/(move['end']-move['start'])))
        try:progress=move_progress(move,u)
        except ValueError as error:raise CompileError(str(error)) from error
        e=progress['translation']  # Timing and spatial path are independent.
        pa,pb=xyz(a['cameraPosition']),xyz(b['cameraPosition']);translation=move.get('translation',{'kind':'arc'})
        kind=translation['kind'];pos=lerp(pa,pb,e)
        if kind=='locked':pos=pa
        elif kind=='arc':
            delta=sub(pb,pa);horizontal=math.hypot(delta[0],delta[2]);bend=translation.get('bend',min(120,horizontal*.2))
            control=translation.get('control')
            control=xyz(control) if control else add(lerp(pa,pb,.5),(-delta[2]*bend/max(1,horizontal),0,delta[0]*bend/max(1,horizontal)))
            pos=add(add(mul(pa,(1-e)**2),mul(control,2*(1-e)*e)),mul(pb,e*e))
        elif kind=='orbit':
            pivot=translation['pivot'];cx,_,cz=xyz(pivot)
            ra=math.hypot(pa[0]-cx,pa[2]-cz);rb=math.hypot(pb[0]-cx,pb[2]-cz)
            aa=math.degrees(math.atan2(pa[0]-cx,pa[2]-cz));ab=math.degrees(math.atan2(pb[0]-cx,pb[2]-cz))
            az=math.radians(angular_lerp(aa,ab,e));r=ra*(1-e)+rb*e
            pos=(cx+r*math.sin(az),pa[1]*(1-e)+pb[1]*e,cz+r*math.cos(az))
        elif kind=='track':
            pid=str(translation['participant_id']);d=self.world.at(t,[pid])
            start=self.world.at(move['start'],[pid])['positions'][pid];end=self.world.at(move['end'],[pid])['positions'][pid]
            offsets=lerp(sub(pa,xyz(start)),sub(pb,xyz(end)),e)
            pos=add(xyz(d['positions'][pid]),offsets)
        elif kind not in ('straight','dolly'):raise CompileError('Unknown translation kind '+kind)
        zoom=progress['zoom'];turn=progress['rotation']
        fov=a['fieldOfView'] if move.get('zoom','interpolate')=='locked' else a['fieldOfView']*(1-zoom)+b['fieldOfView']*zoom
        rotation=move.get('rotation',{'kind':'interpolate'});rk=rotation['kind']
        if rk=='locked':rot=copy.deepcopy(a['cameraRotation'])
        elif rk=='look_at':
            target=self.world.at(t,[rotation['participant_id']])['positions'][str(rotation['participant_id'])]
            target=dict(target);target['y']+=rotation.get('height',150);rot=look_at(obj(pos),target)
        elif rk=='screen_track':
            if 'participant_id' not in rotation:raise CompileError('screen_track requires an explicit participant_id')
            pid=str(rotation['participant_id']);aspect=self.policy['aspect']
            if not all(math.isfinite(v) for pose in [a,b] for v in [*xyz(pose['cameraPosition']),*xyz(pose['cameraRotation']),pose['fieldOfView']]):
                raise CompileError('Screen-track endpoint pose is nonfinite')
            target_a=self.body_anchor(self.world.at(move['start'],[pid]),pid)
            target_b=self.body_anchor(self.world.at(move['end'],[pid]),pid)
            qa,qb=project(target_a,a,aspect),project(target_b,b,aspect)
            if qa is None or qb is None or not all(math.isfinite(v) for q in [qa,qb] for v in q):
                raise CompileError('Screen-track endpoint target is behind camera or nonfinite')
            screen=lerp(qa[:2],qb[:2],turn)
            target=self.body_anchor(self.world.at(t,[pid]),pid)
            reference={q:angular_lerp(a['cameraRotation'][q],b['cameraRotation'][q],turn) for q in ['x','y','z']}
            try:rot=rotation_for_screen_target(obj(pos),target,screen,fov,aspect,reference)
            except (ValueError,OverflowError) as error:raise CompileError(str(error)) from error
            # Preserve authored Euler values exactly at either endpoint, including
            # equivalent +/-360 representations and vertical-camera yaw.
            if u==0:rot=copy.deepcopy(a['cameraRotation'])
            elif u==1:rot=copy.deepcopy(b['cameraRotation'])
        elif rk in ('interpolate','pan','tilt'):
            rot={q:angular_lerp(a['cameraRotation'][q],b['cameraRotation'][q],turn) for q in ['x','y','z']}
        else:raise CompileError('Unknown rotation kind '+rk)
        return {'cameraPosition':obj(pos),'cameraRotation':rot,'fieldOfView':fov}

    def compile_shot(self,s):
        if s['mode'] not in ['cinematic','overhead','gameplay']:raise CompileError('Unknown shot mode')
        if s.get('local_presence','per_hold') not in ['per_hold','per_time']:raise CompileError('Unknown local_presence policy')
        if s.get('local_presence')=='per_time' and s.get('scope')!='all_local':
            raise CompileError('local_presence=per_time requires scope=all_local')
        if s['mode']=='gameplay' and s.get('scope')!='all_local':raise CompileError('Normal gameplay requires scope=all_local and complete roster samples')
        if s['end']<=s['start'] or s.get('speed',1)<=0:raise CompileError('Invalid time/speed')
        if (s['end']-s['start'])/s.get('speed',1)<self.policy['min_shot_output_seconds']-1e-6:
            raise CompileError('Shot is shorter than min_shot_output_seconds; let the scene develop before the next cut')
        for move in s.get('moves',[]):
            try:validate_move_curves(move)
            except ValueError as error:raise CompileError(str(error)) from error
            coverage=move.get('coverage','union')
            if coverage not in ['union','hero']:raise CompileError('Unknown move coverage policy')
            if coverage=='hero' and (s['mode']!='cinematic' or s.get('scope','explicit')!='explicit'):
                raise CompileError('Hero reveal coverage is only allowed for explicit cinematic shots; gameplay/all_local requires union')
        ids=self.subjects(s);frames=s['frames'];moves=s.get('moves',[]);speed=s.get('speed',1)
        if not frames or len(moves)!=len(frames)-1:raise CompileError('Frames must be connected by exactly one move each')
        if len({f['id'] for f in frames})!=len(frames):raise CompileError('Duplicate frame IDs')
        if abs(frames[0]['at']-s['start'])>1e-6 or abs(frames[-1]['hold_until']-s['end'])>1e-6:raise CompileError('Frames must fill shot start/end')
        for frame in frames:
            aftermath=frame.get('empty_aftermath')
            if not aftermath:continue
            deaths=[e for e in s.get('settle_events',[]) if e.get('kind')=='death' and frame['at']<=e['at']<=frame['hold_until']]
            if (frame is not frames[-1] or 'tracking' in frame or 'pose' not in frame
                or not aftermath.get('provenance',{}).get('source') or not deaths
                or not max(e['at'] for e in deaths)<=aftermath['start']<aftermath['end']
                or aftermath['end']!=frame['hold_until']):
                raise CompileError('Empty aftermath requires the final static explicit pose, death provenance and a bounded interval after its final authored death')
        settle_reports=[]
        for event in s.get('settle_events',[]):
            if not isinstance(event.get('provenance'),dict) or not event['provenance'].get('source'):
                raise CompileError('Settle event needs authored provenance.source')
            if not event.get('kind') or not s['start']<=event['at']<event['hold_until']<=s['end']:
                raise CompileError('Settle event must have a positive interval fully inside the shot; cut cannot precede hold_until')
            if 'participant_id' in event and str(event['participant_id']) not in self.world.roster:
                raise CompileError('Unknown settle-event participant')
            held=next((f for f in frames if f['at']<=event['at'] and f['hold_until']>=event['hold_until']),None)
            if held is None or any(m['start']<event['hold_until'] and m['end']>event['at'] for m in moves):
                raise CompileError('Settle event requires one stationary held frame covering at..hold_until; camera move is too early')
            if 'tracking' in held and held['tracking'].get('stop_at',float('inf'))>event['at']:
                raise CompileError('Settle event requires tracking.stop_at no later than event.at; use timed priority subjects for moving aftermath coverage')
            settle_reports.append({**copy.deepcopy(event),'held_frame_id':held['id'],
                'output_hold_seconds':(event['hold_until']-event['at'])/speed,
                'compiler_checks':'stationary camera and authored interval only; animation completion is not pixel-certified by compiler'})
        self._tracking_priorities=[p for f in frames for p in f.get('tracking',{}).get('priority_subjects',[])]
        solved={};ended={};rigs={};reports=[]
        frame_sets=[self.frame_subjects(s,f,ids) for f in frames]
        move_sets=[[str(s['hero'])] if m.get('coverage','union')=='hero' else list(dict.fromkeys(frame_sets[index]+frame_sets[index+1]+
                    (self.local_ids(s,m['start'],m['end']) if s.get('scope')=='all_local' and s.get('local_presence','per_hold')=='per_hold' else [])))
                   for index,m in enumerate(moves)]
        for index,f in enumerate(frames):
            if (f['hold_until']-f['at'])/speed<self.policy['min_hold_seconds']-1e-6:raise CompileError('Hold is too short in output seconds')
            boundaries=[]
            if index:boundaries.append((f['at'],frame_sets[index] if moves[index-1].get('coverage')=='hero' else move_sets[index-1]))
            if index<len(moves):boundaries.append((f['hold_until'],frame_sets[index] if moves[index].get('coverage')=='hero' else move_sets[index]))
            if 'tracking' in f:
                from .tracking import TrackingRig
                try:rig=TrackingRig(self,s,f,frame_sets[index],boundaries)
                except ValueError as error:raise CompileError(str(error)) from error
                rigs[f['id']]=rig;solved[f['id']]=rig.at(f['at']);ended[f['id']]=rig.at(f['hold_until']);report=rig.report
            else:
                solved[f['id']],report=self.solve(s,f,frame_sets[index],boundaries);ended[f['id']]=solved[f['id']]
            reports.append(report)
        for a,b,m in zip(frames,frames[1:],moves):
            if (m['from'],m['to'])!=(a['id'],b['id']) or abs(m['start']-a['hold_until'])>1e-6 or abs(m['end']-b['at'])>1e-6:
                raise CompileError('Move must exactly connect consecutive holds')
            if not 0<(m['end']-m['start'])/speed<=self.policy['max_move_seconds']+1e-6:raise CompileError('Move must be short in output seconds')
            pa,pb=ended[a['id']],solved[b['id']]
            if m.get('rotation',{}).get('kind')=='locked' and pa['cameraRotation']!=pb['cameraRotation']:raise CompileError('Rotation lock conflicts with endpoint')
            if m.get('translation',{}).get('kind')=='locked' and pa['cameraPosition']!=pb['cameraPosition']:raise CompileError('Position lock conflicts with endpoint')
            if m.get('zoom')=='locked' and pa['fieldOfView']!=pb['fieldOfView']:raise CompileError('Zoom lock conflicts with endpoint')
            rk=m.get('rotation',{}).get('kind')
            if rk in ('pan','tilt'):
                fixed=['y','z'] if rk=='pan' else ['x','z']
                if any(pa['cameraRotation'][q]!=pb['cameraRotation'][q] for q in fixed):raise CompileError(rk+' violates its locked axes')
            if m.get('translation',{}).get('kind')=='dolly':
                delta=sub(xyz(pb['cameraPosition']),xyz(pa['cameraPosition']));f,r,u=basis(pa['cameraRotation']['x'],pa['cameraRotation']['y'])
                if abs(dot(delta,r))+abs(dot(delta,u))>1:raise CompileError('Dolly endpoint is not along initial optical axis')
            for t,expected in [(m['start'],pa),(m['end'],pb)]:
                actual=self.move_pose(m,pa,pb,t)
                if length(sub(xyz(actual['cameraPosition']),xyz(expected['cameraPosition'])))>.05 or angle(actual,expected)>.05:raise CompileError('Move endpoint conflicts with resolved framing')
        if s['mode']=='overhead':
            poses=list(solved.values());base=poses[0]
            for pose in poses:
                if pose['cameraRotation']!=base['cameraRotation'] or pose['fieldOfView']!=base['fieldOfView'] or abs(pose['cameraPosition']['y']-base['cameraPosition']['y'])>.01:
                    raise CompileError('Overhead orientation/FOV/height must stay fixed within a take')
            if any(m.get('translation',{}).get('kind') not in ('arc','straight','locked') for m in moves):raise CompileError('Overhead only permits short lateral reframes')
        def at(t):
            for f in frames:
                if f['at']-1e-8<=t<=f['hold_until']+1e-8:return rigs[f['id']].at(t) if f['id'] in rigs else copy.deepcopy(solved[f['id']])
            for m in moves:
                if m['start']<=t<=m['end']:return self.move_pose(m,ended[m['from']],solved[m['to']],t)
            raise CompileError('Uncovered time '+str(t))
        # Validate source sample times, dense output checks, and all explicit boundaries.
        times=set(sample_times(s['start'],s['end'],self.policy['validation_step']))
        times.update(t for t in self.world.times if s['start']<=t<=s['end'])
        times.update(t for e in self.body_envelopes for boundary in [e['start'],e['end']]
                     for t in [boundary-1e-7,boundary] if s['start']<=t<=s['end'])
        times.update(t for m in moves for t in sample_times(m['start'],m['end'],self.policy['keyframe_step']*speed))
        times.update(t for rig in rigs.values() for t in rig.times)
        times.update(t for priority in self._tracking_priorities for t in (priority['start'],priority['end']))
        evidence=[]
        for t in sorted(times):
            active=None
            for move_index,m in enumerate(moves):
                if m['start']<=t<=m['end']:
                    active=move_sets[move_index]
                    if m.get('coverage')=='hero':
                        # A reveal may introduce the next frame's cast during
                        # transit; each endpoint still validates its own cast.
                        if abs(t-m['start'])<1e-8:active=frame_sets[move_index]
                        elif abs(t-m['end'])<1e-8:active=frame_sets[move_index+1]
                    break
            if active is None:
                active=next(self.frame_subjects(s,f,ids) for f in frames if f['at']-1e-8<=t<=f['hold_until']+1e-8)
            explicit=active;active=self.required_at(s,t,explicit)
            pose=at(t);d=self.world.at(t,active)
            tracking_checks=[]
            for fid,rig in rigs.items():
                in_frame=rig.start-1e-8<=t<=rig.end+1e-8
                adjacent_move=any(m['start']<=t<=m['end'] and fid in (m['from'],m['to']) for m in moves)
                # Timed mandatory priorities apply throughout the shot, including moves.
                pd,pr,proxies=rig.data(t,base=[])
                priorities=[str(p['participant_id']) for p in rig.priorities if p['start']<=t<=p['end']]
                for pid in priorities:
                    if pid not in active:active=[*active,pid]
                    d['positions'][pid]=pd['positions'][pid];d['dead'][pid]=pd['dead'][pid]
                if in_frame or adjacent_move:
                    try:tracking_checks.append(rig.check(t,pose,base=active,center=in_frame))
                    except ValueError as error:raise CompileError(str(error)) from error
                    rd,_,_=rig.data(t,base=active)
                    d=rd
            rows,line_ok=self.check_pose(d,active,pose,s['mode'])
            if s['mode']=='overhead':
                first=solved[frames[0]['id']]
                if pose['cameraRotation']!={'x':0,'y':90,'z':0} or abs(pose['cameraPosition']['y']-first['cameraPosition']['y'])>.01 or pose['fieldOfView']!=self.policy['overhead_fov']:
                    raise CompileError('Overhead move changes fixed orientation/height/FOV')
            if not line_ok:raise CompileError(f'Action line crossed during {s["id"]} at {t:.3f}')
            if not all(r['inside_safe_frame'] for r in rows):raise CompileError(f'Subject cropped/HUD-covered during {s["id"]} at {t:.3f}')
            row={'time':t,'subjects':rows,'action_line_ok':line_ok}
            if tracking_checks:row['tracking_checks']=[r['tracking'] for r in tracking_checks]
            if s.get('local_presence')=='per_time':row['local_membership']=self.local_presence_report(s,t,explicit,active)
            evidence.append(row)
        tracks={q:[] for q in ['cameraPosition','cameraRotation','fieldOfView']}
        ktimes=set(t for f in frames for t in [f['at'],f['hold_until']])
        ktimes.update(t for m in moves for t in sample_times(m['start'],m['end'],self.policy['keyframe_step']*speed))
        ktimes.update(t for rig in rigs.values() for t in rig.times)
        for t in sorted(ktimes):
            pose=at(t)
            for field in tracks:
                value=pose[field]
                # Unwrap Euler yaw across +/-180 so native linear interpolation cannot spin the long way.
                if field=='cameraRotation' and tracks[field]:
                    previous=tracks[field][-1]['value'];value={q:angular_lerp(previous[q],value[q],1) for q in value}
                tracks[field].append({'time':t,'value':value,'blend':'linear'})
        tracks['playbackSpeed']=[{'time':s['start'],'value':speed,'blend':'snap'},{'time':s['end'],'value':speed,'blend':'snap'}]
        return {'id':s['id'],'start':s['start'],'end':s['end'],'speed':speed,
                'expected_output_seconds':(s['end']-s['start'])/speed,'mode':s['mode'],
                'scope':s.get('scope','explicit'),'subjects':[self.world.roster[i] for i in ids],
                'local_presence':s.get('local_presence','per_hold'),
                'local_scope_definition':{'centers':list(dict.fromkeys([s['hero'],*s['subjects'],*s.get('local_centers',[])])),
                    'radius':s.get('local_radius',2400),'method':
                        'per-time complete-roster radius scan plus explicit frame subjects; moves retain adjacent explicit sets and current local actors; shot metadata is overall union; not semantic fight detection'
                        if s.get('local_presence')=='per_time' else
                        'per-hold temporal neighborhood union; adjacent hold sets plus move-local entrants during moves; shot metadata is overall union; not semantic fight detection'},
                'labels':s.get('labels','native'),'render':hud(s['mode'],s.get('labels','native')),
                'sequence':tracks,'first_pose':at(s['start']),'last_pose':at(s['end']),
                'frames':frames,'moves':moves,'frame_reports':reports,'coverage':evidence,
                'settle_events':settle_reports,
                'move_coverage_reports':[{'from':m['from'],'to':m['to'],'coverage':m.get('coverage','union'),
                    'motion_curves':describe_move_curves(m),
                    'during_move_participants':[int(pid) for pid in move_sets[i]],
                    'dynamic_local_participants_added_each_sample':s.get('local_presence')=='per_time',
                    'start_frame_participants':[int(pid) for pid in frame_sets[i]],
                    'end_frame_participants':[int(pid) for pid in frame_sets[i+1]],
                    'limitations':'Sampled body/frame and action-line geometry only; hero reveal does not certify other actors visible during transit; no terrain/FX occlusion proof'}
                    for i,m in enumerate(moves)],
                'warnings':(['Explicit subject set; completeness of local fight not certified.'] if s.get('scope','explicit')!='all_local' else [])+
                           (['Authored hero reveal: nonhero participants may be offscreen during a move; each held endpoint covers its own subjects.'] if any(m.get('coverage')=='hero' for m in moves) else [])+
                           (['Foreground preference unmet in one or more holds.'] if any(r['foreground_preference_met'] is False for r in reports) else [])}
