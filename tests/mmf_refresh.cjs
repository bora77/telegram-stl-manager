const assert=require('node:assert/strict');
const fs=require('node:fs');
const vm=require('node:vm');
const source=fs.readFileSync('web/mmf-view.js','utf8');
function fixture(){
 const requests=[];
 const context=vm.createContext({AbortSignal,Event,window:{dispatchEvent(){}},request:action=>new Promise(resolve=>requests.push({action,resolve})),render(){},artists(){},notice(){}});
 vm.runInContext("let data={active:true,job:{phase:'uploading'},preparations:{},creators:[]},dirty=false,inFlight=false;"+
  source.slice(source.indexOf('let stateRequest='),source.indexOf('async function act(')),context);
 return {requests,run:code=>vm.runInContext(code,context)};
}
const state=phase=>({active:phase==='uploading',job:{phase},preparations:{release:{phase}},creators:[]});
(async()=>{
 // A release submission must trigger another full refresh even when the
 // periodic request started before the submission and is still in flight.
 let f=fixture(),first=f.run('refresh()'),after=f.run('refresh(false,true)');
 assert.equal(f.requests.length,1);
 f.requests[0].resolve(state('uploading'));await first;await new Promise(setImmediate);
 assert.equal(f.requests.length,2);
 f.requests[1].resolve(state('queued'));await after;
 assert.equal(f.run('data.job.phase'),'queued');
 // Delayed full-state replies cannot re-disable a button after newer progress.
 f=fixture();first=f.run('refresh()');let progress=f.run('refreshProgress()');
 f.requests[1].resolve(state('complete'));await progress;
 f.requests[0].resolve(state('uploading'));await first;
 assert.equal(f.run('data.job.phase'),'complete');assert.equal(f.run('data.active'),false);
 // The opposite response order must also retain the newer snapshot.
 f=fixture();progress=f.run('refreshProgress()');first=f.run('refresh()');
 f.requests[1].resolve(state('complete'));await first;
 f.requests[0].resolve(state('uploading'));await progress;
 assert.equal(f.run('data.job.phase'),'complete');
 console.log('Passed: post-action refresh and both out-of-order response races.');
})().catch(error=>{console.error(error);process.exitCode=1});
