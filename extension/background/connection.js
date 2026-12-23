// Shared by both lanes. No background polling or network work on a healthy start.
export const CHATGPT_URL='https://chatgpt.com/';
const PROBE_TIMEOUT_MS=4000;
let pending, failures=0, nextCheck=0;

// A completed dictation is stronger evidence than an earlier reachability check.
export function confirmed(){
  pending=null;
  failures=nextCheck=0;
}

export function connection(verify=false){
  if(navigator.onLine===false){nextCheck=0;return 'offline';}
  if(!verify && !failures)return 'online';
  if(!pending && Date.now()>=nextCheck){
    // Same origin as dictation, no credentials, audio, transcript or user URL.
    const request=fetch(CHATGPT_URL,{
      method:'HEAD',credentials:'omit',cache:'no-store',redirect:'manual',
      referrerPolicy:'no-referrer',signal:AbortSignal.timeout(PROBE_TIMEOUT_MS)
    });
    pending=request;
    request.then(r=>r.status!==408 && r.status!==429 && r.status<500,()=>false).then(ok=>{
      if(pending!==request)return;
      pending=null;
      failures=ok?0:failures+1;
      nextCheck=Date.now()+(ok?15000:Math.min(15000,2000*2**Math.min(failures-1,3)));
    });
  }
  if(failures)return 'unreachable';
  return pending?'checking':'online';
}
