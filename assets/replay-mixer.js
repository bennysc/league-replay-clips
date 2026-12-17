/* One transport for picture and all independent audio stems. */
(function (global) {
'use strict';
class SyncedTransport {
  constructor(video, stems, onState = () => {}) {
    this.video = video; this.stems = stems; this.media = [video, ...stems];
    this.onState = onState; this.wanted = false; this.syncing = false;
    this.pending = null; this.generation = 0; this.timer = null; this.driftTicks = 0; this.state = 'paused';
    video.defaultMuted = true; video.muted = true; video.volume = 0;
    video.addEventListener('volumechange', () => {
      if (!video.muted) video.muted = true;
      if (video.volume !== 0) video.volume = 0;
    });
    video.addEventListener('ended', () => { this.pause(); this.emit('ended'); });
    video.addEventListener('ratechange', () => stems.forEach(a => { a.playbackRate = video.playbackRate; }));
    video.addEventListener('pause', () => {
      if (this.wanted && !this.syncing && video.paused && !video.ended) this.pause();
    });
    this.media.forEach(m => {
      m.addEventListener('waiting', () => { if (this.wanted && !this.syncing) this.recover(); });
      m.addEventListener('error', () => this.fail(new Error('Could not load ' + (m.dataset?.label || 'video') + '. Reload the page to retry.')));
    });
  }
  emit(state, error) { this.state = state; this.onState({state, wanted: this.wanted, error}); }
  stopClock() { if (this.timer) clearInterval(this.timer); this.timer = null; }
  pauseMedia() { this.media.forEach(m => m.pause()); }
  pause() {
    this.wanted = false; this.generation++; this.syncing = false;
    if (this.pending) this.pending.abort(); this.pending = null;
    this.stopClock(); this.pauseMedia(); this.emit('paused');
  }
  fail(error) { this.pause(); this.emit('error', error); }
  waitFor(m, event, predicate, signal, timeout = 20000) {
    if (signal?.aborted) return Promise.reject(new Error('Playback superseded'));
    if (predicate()) return Promise.resolve();
    return new Promise((resolve, reject) => {
      let timer;
      const cleanup = () => { clearTimeout(timer); m.removeEventListener(event, check); m.removeEventListener('error', error); signal?.removeEventListener('abort', abort); };
      const check = () => { if (predicate()) { cleanup(); resolve(); } };
      const error = () => { cleanup(); reject(new Error('Could not load ' + (m.dataset?.label || 'video'))); };
      const abort = () => { cleanup(); reject(new Error('Playback superseded')); };
      signal?.addEventListener('abort', abort, {once:true});
      m.addEventListener(event, check); m.addEventListener('error', error);
      timer = setTimeout(() => { cleanup(); reject(new Error('Timed out loading ' + (m.dataset?.label || 'video') + '. Try play again.')); }, timeout);
    });
  }
  async prepare(m, time, signal) {
    m.preload = 'auto';
    if (signal.aborted) throw new Error('Playback superseded');
    if (m.readyState < 1) {
      m.preload = 'auto';
      const loaded = this.waitFor(m, 'loadedmetadata', () => m.readyState >= 1, signal);
      m.load(); await loaded;
      if (signal.aborted) throw new Error('Playback superseded');
    }
    const target = Math.max(0, Math.min(time, Number.isFinite(m.duration) ? m.duration : time));
    if (Math.abs(m.currentTime - target) > 0.005) {
      m.currentTime = target;
      await this.waitFor(m, 'seeked', () => !m.seeking && Math.abs(m.currentTime - target) <= 0.025, signal);
    }
    if (m.readyState < 3 && target < m.duration - 0.02) await this.waitFor(m, 'canplay', () => m.readyState >= 3, signal);
  }
  async transition(time, resume, label = 'loading') {
    if (this.pending) this.pending.abort();
    const controller = new AbortController(); this.pending = controller;
    const token = ++this.generation;
    this.wanted = resume; this.syncing = true; this.stopClock(); this.pauseMedia(); this.emit(label);
    try {
      await Promise.all(this.media.map(m => this.prepare(m, time, controller.signal)));
      if (token !== this.generation) return;
      this.stems.forEach(a => { a.playbackRate = this.video.playbackRate; });
      if (!resume) { this.syncing = false; this.emit('paused'); return; }
      // Invoke all play calls in the same turn. Muted tracks keep advancing too.
      await Promise.all(this.media.map(m => m.play()));
      if (token !== this.generation) { if (!this.wanted) this.pauseMedia(); return; }
      this.syncing = false; this.driftTicks = 0; this.emit('playing');
      this.timer = setInterval(() => this.checkSync(), 100);
    } catch (error) { if (token === this.generation) this.fail(error); }
  }
  play() {
    const time = this.video.ended || this.video.currentTime >= this.video.duration - 0.02 ? 0 : this.video.currentTime;
    return this.transition(time, true);
  }
  seek(time) { return this.transition(time, this.wanted, 'seeking'); }
  recover() { return this.transition(this.video.currentTime, true, 'buffering'); }
  checkSync() {
    if (!this.wanted || this.syncing || this.video.paused) return;
    if (this.media.some(m => m.readyState < 3 && !m.ended)) { this.recover(); return; }
    const drift = Math.max(0, ...this.stems.filter(a => !a.ended).map(a => Math.abs(a.currentTime - this.video.currentTime)));
    // No ongoing speed nudges/time stretching. Recover together only after a sustained >100ms drift.
    this.driftTicks = drift > 0.10 ? this.driftTicks + 1 : 0;
    if (this.driftTicks >= 3) this.recover();
  }
  snapshot() { return {state:this.state, wanted:this.wanted, syncing:this.syncing, videoTime:this.video.currentTime, audioTimes:this.stems.map(a => a.currentTime), paused:this.media.map(m => m.paused)}; }
}
if (typeof module !== 'undefined' && module.exports) module.exports = {SyncedTransport};
if (typeof document === 'undefined') return;
const players = [];
const format = t => { t = Number.isFinite(t) ? Math.max(0,t) : 0; return Math.floor(t/60) + ':' + (t%60).toFixed(1).padStart(4,'0'); };
for (const article of document.querySelectorAll('article[data-replay]')) {
  const video = article.querySelector('video');
  const tracks = [...article.querySelectorAll('.track')].map(row => ({row, audio:row.querySelector('audio'), muted:false, volume:1}));
  const play = article.querySelector('[data-play]'), seek = article.querySelector('[data-seek]');
  const clock = article.querySelector('[data-time]'), status = article.querySelector('[data-status]');
  const master = article.querySelector('[data-master]'), masterMute = article.querySelector('[data-master-mute]');
  let solo = null, masterMuted = false, dragging = false;
  const updateMix = () => {
    for (const [i,t] of tracks.entries()) {
      const audible = !masterMuted && !t.muted && (solo === null || solo === i);
      t.audio.muted = !audible; t.audio.volume = Number(master.value)/100 * t.volume;
      t.row.dataset.audible = String(audible && t.audio.volume > 0);
      const button = t.row.querySelector('[data-mute]'), only = t.row.querySelector('[data-solo]');
      button.textContent = t.muted ? 'Unmute' : 'Mute'; button.setAttribute('aria-pressed',String(t.muted));
      button.setAttribute('aria-label',(t.muted?'Unmute ':'Mute ')+t.audio.dataset.label);
      only.setAttribute('aria-pressed',String(solo === i));
    }
    masterMute.textContent = masterMuted ? 'Unmute all' : 'Mute all'; masterMute.setAttribute('aria-pressed',String(masterMuted));
  };
  const transport = new SyncedTransport(video, tracks.map(t=>t.audio), ({state,error}) => {
    play.textContent = transport.wanted ? 'Pause' : 'Play';
    play.setAttribute('aria-label',(transport.wanted?'Pause ':'Play ')+article.dataset.replay);
    const labels = {paused:'Paused',playing:'In sync',loading:'Loading tracks…',seeking:'Seeking together…',buffering:'Buffering together…',ended:'Finished',error:error?.message || 'Playback error'};
    status.textContent = labels[state]; status.dataset.state = state;
  });
  const toggle = () => {
    if (transport.wanted) transport.pause();
    else { players.forEach(p => { if (p !== transport) p.pause(); }); transport.play(); }
  };
  players.push(transport);
  play.addEventListener('click',toggle); video.addEventListener('click',toggle);
  article.querySelector('[data-restart]').addEventListener('click',()=>transport.seek(0));
  seek.addEventListener('input',()=>{ dragging = true; clock.textContent = format(Number(seek.value))+' / '+format(video.duration); });
  seek.addEventListener('change',()=>{ dragging=false;transport.seek(Number(seek.value)); });
  const updateTime = () => {
    if (!dragging) { seek.max=Number.isFinite(video.duration)?String(video.duration):'0';seek.value=String(video.currentTime);clock.textContent=format(video.currentTime)+' / '+format(video.duration); }
    seek.setAttribute('aria-valuetext',format(Number(seek.value))+' of '+format(video.duration));
  };
  video.addEventListener('timeupdate',updateTime);video.addEventListener('loadedmetadata',updateTime);
  master.addEventListener('input',()=>{ article.querySelector('[data-master-value]').textContent=master.value+'%';updateMix(); });
  masterMute.addEventListener('click',()=>{ masterMuted=!masterMuted;updateMix(); });
  tracks.forEach((t,i)=>{
    t.row.querySelector('[data-mute]').addEventListener('click',()=>{ t.muted=!t.muted;updateMix(); });
    t.row.querySelector('[data-solo]').addEventListener('click',()=>{ solo=solo===i?null:i;updateMix(); });
    t.row.querySelector('[data-volume]').addEventListener('input',e=>{ t.volume=Number(e.target.value)/100;t.row.querySelector('output').textContent=e.target.value+'%';updateMix(); });
  });
  article.querySelector('[data-fullscreen]').addEventListener('click',async()=>{
    try { if (document.fullscreenElement) await document.exitFullscreen();else await article.querySelector('.player').requestFullscreen(); }
    catch { status.textContent='Fullscreen is unavailable in this browser.'; }
  });
  article.querySelector('.player').addEventListener('keydown',e=>{
    if (['INPUT','BUTTON','A'].includes(e.target.tagName)) return;
    if (e.code==='Space') { e.preventDefault();toggle(); }
    if (e.code==='ArrowLeft'||e.code==='ArrowRight') { e.preventDefault();transport.seek(Math.max(0,Math.min(video.duration,video.currentTime+(e.code==='ArrowRight'?5:-5)))); }
  });
  article.replayMixer=transport;updateMix();updateTime();
}
global.replayMixers=players;
})(typeof window !== 'undefined' ? window : globalThis);
