import {connection} from './connection.js';

// One foreground capture, at most two independent ChatGPT documents.
// The daemon owns PCM. Queue entries contain only routing and timing information.
export class DictationQueue {
  constructor(primary, spare, send, graceMs=2000) {
    this.primary=primary;
    this.spare=spare;
    this.send=send;
    this.graceMs=graceMs;
    this.jobs=new Map();
    this.warming=null;
    this.retryAfter=0;
    this.timer=null;
  }

  enqueue(dest, keyAt) {
    const id=dest.sessionId;
    if(this.jobs.has(id))return {ok:false,error:'录音编号重复。'};
    if(this.jobs.size>=5)return {ok:false,error:'听写队列已满，录音已保留。'};
    // Bind at F9, even if neither worker is available yet. Never look at
    // the currently focused field again when dequeuing.
    const job={id, dest, keyAt, queuedAt:Date.now()};
    this.jobs.set(id,job);
    dest.binding=this.primary.bindDesktopEditor(dest,id);
    dest.binding.then(ref=>{
      if(!this.jobs.has(id))return;
      job.ref=ref;
      this.pump();
      if(!job.lane)this.send({type:'scheduled',sessionId:id,queued:true,detail:this.primary.editorHint(ref)});
    }).catch(()=>this.fail(job,'请先切回目标输入框，再按 F8 重试。','focus-target'));
    return {ok:true};
  }

  next() {
    const occupied=new Set();
    for(const job of this.jobs.values()){
      if(!job.ref)return; // capture order matters for two starts in the same field
      const key=job.ref.editorKey;
      if(!job.lane && (!key || !occupied.has(key)))return job;
      if(key)occupied.add(key);
    }
  }

  pump() {
    clearTimeout(this.timer);
    const job=this.next();
    if(!job)return;
    if(!this.primary.owner && !this.primary.busy()){
      this.assign(job,this.primary);
      return this.pump();
    }
    if(this.spare.owner || this.warming || this.spare.busy())return;
    if(connection()!=='online'){
      this.timer=setTimeout(()=>this.pump(),1000);
      return;
    }
    if(this.spare.warm)return this.assign(job,this.spare);
    const delay=Math.max(this.retryAfter,job.queuedAt+this.graceMs)-Date.now();
    if(delay>0){
      this.timer=setTimeout(()=>this.pump(),delay);
      return;
    }
    // Don't reserve a task for a cold page. The primary can still win the race.
    this.warming=this.spare.prepare().catch(()=>false).then(ready=>{
      this.warming=null;
      this.spare.warm=ready;
      if(!ready)this.retryAfter=Date.now()+15000;
      this.pump();
    });
  }

  assign(job,lane) {
    lane.owner=job.id;
    job.lane=lane;
    job.dest.queueMs=Date.now()-job.queuedAt;
    this.send({type:'scheduled',sessionId:job.id,queued:false,lane:lane.number,detail:lane.editorHint(job.ref)});
    job.start=lane.run('toggle',null,job.dest,job.keyAt);
    job.start.then(result=>{
      if(!result.ok && this.jobs.has(job.id))this.fail(job,result.error);
    }).catch(()=>this.fail(job,'听写页接入失败。'));
  }

  async relay(message) {
    const job=this.jobs.get(message.sessionId);
    if(!job?.lane)return {ok:false,error:'录音任务已结束。'};
    // A stop can arrive while the replacement device is still being attached.
    // Sequence both on this job only. Other sessions remain independent.
    const action=message.finishMic?'finish-mic':'reconnect-mic';
    const operation=job.start.then(result=>{
      if(!result.ok || this.jobs.get(job.id)!==job)return {ok:false};
      return job.lane.run(action,null,message,message.keyAt,message.reason);
    });
    if(action==='reconnect-mic')job.start=operation;
    return operation;
  }

  cancel(id, failure) {
    const job=this.jobs.get(id);
    if(!job)return {ok:false};
    if(job.lane)return job.lane.run('cancel',null,{sessionId:id,failure});
    this.fail(job,failure);
    return {ok:true};
  }

  fail(job,error,fix) {
    if(!this.jobs.delete(job.id))return;
    if(job.lane?.owner===job.id)job.lane.owner=null;
    job.dest.binding.then(ref=>this.primary.forget(ref)).catch(()=>{});
    this.send({type:'status',sessionId:job.id,phase:error?'error':'cancelled',fix,
               status:error||'听写已取消。',ok:!error});
    this.pump();
  }

  ended(lane,id) {
    if(!lane.owner)return this.pump();
    if(lane.owner!==id)return;
    lane.owner=null;
    this.jobs.delete(id);
    if(lane===this.spare)lane.armExpiry();
    this.pump();
  }

  clear() {
    clearTimeout(this.timer);
    for(const job of this.jobs.values()){
      if(job.lane)job.lane.owner=null;
      else job.dest.binding.then(ref=>this.primary.forget(ref)).catch(()=>{});
    }
    this.jobs.clear();
  }
}
