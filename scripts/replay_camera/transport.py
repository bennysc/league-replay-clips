"""Bounded linear-key reduction for the Replay API's request-size ceiling.

The source plan remains authoritative. All framing/move/stop boundaries stay
exact, and every discarded key is checked against the transmitted linear curve.
"""
import copy,json,math,bisect

def components(value):return list(value.values()) if isinstance(value,dict) else [value]
def delta(a,b):return math.sqrt(sum((x-y)**2 for x,y in zip(components(a),components(b))))
def interp(a,b,u):return {k:a[k]+(b[k]-a[k])*u for k in a} if isinstance(a,dict) else a+(b-a)*u

def reduce_track(track,tolerance,protected):
 if len(track)<=2:return copy.deepcopy(track),0
 times=[k['time'] for k in track];keep={0,len(track)-1}
 keep.update(i for i,k in enumerate(track) if any(abs(k['time']-t)<1e-7 for t in protected))
 stack=list(zip(sorted(keep),sorted(keep)[1:]))
 while stack:
  a,b=stack.pop()
  if b-a<=1:continue
  worst=-1;index=None
  for i in range(a+1,b):
   u=(times[i]-times[a])/(times[b]-times[a]);error=delta(track[i]['value'],interp(track[a]['value'],track[b]['value'],u))
   if error>worst:worst=error;index=i
  if worst>tolerance:
   keep.add(index);stack.extend([(a,index),(index,b)])
 selected=[copy.deepcopy(track[i]) for i in sorted(keep)];kept_times=[k['time'] for k in selected];maximum=0
 for key in track:
  i=bisect.bisect_left(kept_times,key['time'])
  if i==0:estimate=selected[0]['value']
  elif i==len(selected):estimate=selected[-1]['value']
  else:
   a,b=selected[i-1:i+1];u=(key['time']-a['time'])/(b['time']-a['time']);estimate=interp(a['value'],b['value'],u)
  maximum=max(maximum,delta(key['value'],estimate))
 assert maximum<=tolerance+1e-8
 return selected,maximum

def wire_sequence(shot):
 protected=[shot['start'],shot['end']]
 for f in shot['frames']:
  protected.extend([f['at'],f['hold_until']])
  if 'stop_at' in f.get('tracking',{}):protected.append(f['tracking']['stop_at'])
 for m in shot['moves']:protected.extend([m['start'],m['end']])
 tolerances={'cameraPosition':.2,'cameraRotation':.01,'fieldOfView':.0001}
 result={};errors={};counts={}
 for field,track in shot['sequence'].items():
  if field in tolerances:result[field],errors[field]=reduce_track(track,tolerances[field],protected)
  else:result[field]=copy.deepcopy(track)
  counts[field]={'original':len(track),'transmitted':len(result[field])}
 report={'method':'Bounded linear key reduction; source framing, move and stop boundaries preserved exactly','original_json_bytes':len(json.dumps(shot['sequence']).encode()),'wire_json_bytes':len(json.dumps(result).encode()),'maximum_error':errors,'tolerances':tolerances,'counts':counts,'pixel_visibility':'No new terrain/mesh visibility guarantee; this only bounds deviation from the compiled camera curve.'}
 assert report['wire_json_bytes']<250000,'Replay API payload still too large'
 return result,report
