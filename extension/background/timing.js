// Keep 250 ms of text stability, counting time already observed before the idle button.
export const TRANSCRIBE_TIMEOUT_MS=90000;
export const PAGE_LOAD_MS=180000;
export const OPENED_GRACE_MS=2000;
export const STALL_MS=6000;
export const OUTAGE_MS=10*60*1000;
export const STABLE_MS=250;
export const PREVIEW_MS=8000;
export const READY_STABLE_MS=80;
// An empty editor is inconclusive. Do not reuse that document for another recording.
export const EMPTY_MS=1500;
// Recordings end automatically at this length and are transcribed, never discarded.
// Tests may shorten it (daemon settings.json recordLimitMs, or chrome.storage.local.recordLimitMs).
export const RECORD_LIMIT_MS=8*60*1000;
export const pause=ms=>new Promise(r=>setTimeout(r,ms));
export function mark(s,name,at=Date.now()){(s.t??={})[name]=at;}
