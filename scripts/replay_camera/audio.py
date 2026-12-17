"""Capture a separate real-time audio source with the same game-time camera path."""
import copy,json,subprocess
from pathlib import Path
from .renderer import ReplayAPI,capture
from .transport import wire_sequence

class AudioPassAPI(ReplayAPI):
    def __init__(self,shot,tail_seconds=0):
        super().__init__();self.wire,self.transport=wire_sequence(shot)
        self.tail_seconds=tail_seconds;self.end=None;self.tail_since=None
    def request(self,resource,body=None):
        import time
        if resource=='sequence' and body:body=self.wire
        if resource=='recording' and body and body.get('recording') and self.tail_seconds:
            self.end=body['endTime'];body={**body,'endTime':-1};self.tail_since=None
        result=super().request(resource,body)
        if resource=='recording' and self.end is not None and result.get('recording') and result.get('currentTime',0)>=self.end-.025:
            if self.tail_since is None:self.tail_since=time.monotonic()
            elif time.monotonic()-self.tail_since>=self.tail_seconds:
                result=super().request('recording',{'recording':False});self.end=None
        return result

def realtime_plan(compiled,preroll=8,postroll=3,maximum_time=None):
    p=copy.deepcopy(compiled)
    if len(p['shots'])!=1:raise ValueError('One continuous shot required')
    s=p['shots'][0];original=[s['start'],s['end']];s['start']=max(0,s['start']-preroll)
    s['end']=min(s['end']+postroll,maximum_time) if maximum_time else s['end']+postroll
    s['speed']=1;s['expected_output_seconds']=s['end']-s['start'];s['id']+='-audio'
    for field,track in s['sequence'].items():
        if field=='playbackSpeed':s['sequence'][field]=[{'time':s['start'],'value':1,'blend':'linear'},{'time':s['end'],'value':1,'blend':'linear'}]
        else:s['sequence'][field]=[{'time':s['start'],'value':copy.deepcopy(track[0]['value']),'blend':'linear'},*track,{'time':s['end'],'value':copy.deepcopy(track[-1]['value']),'blend':'linear'}]
    p['audio_source']={'original_game_interval':original,'preroll':preroll,'postroll':postroll,'playback_speed':1,'camera':'Same game-time path; first/last poses held outside the cinematic interval'}
    return p

def capture_realtime(compiled,folder,preflight,ffmpeg,media_probe,tail_seconds=0):
    folder=Path(folder);folder.mkdir(parents=True,exist_ok=True);s=compiled['shots'][0]
    if s['speed']!=1:raise ValueError('Audio pass must run at normal game speed')
    api=AudioPassAPI(s,tail_seconds)
    (folder/'compiled-audio-plan.json').write_text(json.dumps(compiled,indent=2))
    rows=capture(compiled,folder,preflight,api=api,media_probe=media_probe,capture_fps=10,extra_wall_seconds=tail_seconds)
    raw=Path(rows[0]['path']);target=folder/'source.wav'
    subprocess.run([str(ffmpeg),'-hide_banner','-loglevel','error','-n','-i',str(raw),'-map','0:a:0','-ac','2','-ar','48000','-c:a','pcm_s24le',str(target)],check=True)
    report={'wav':str(target.resolve()),'game_start':rows[0]['actual_game_start'],'game_speed':1,'source_codec':'Native replay recorder audio; decoded to PCM, not an uncompressed original','sample_rate':48000,'channels':2,'tail_wall_seconds':tail_seconds,'capture':rows[0]}
    (folder/'audio-source.json').write_text(json.dumps(report,indent=2));return report
