(()=>{
const $=id=>document.getElementById(id);let state=null,busy=false;
async function call(action,payload){const r=await fetch('/api/setup'+(action?'/'+action:''),{cache:'no-store',...(payload?{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(payload)}:{})});const d=await r.json();if(!r.ok)throw Object.assign(Error(d.error||'Setup failed'),{code:d.code});return d}
function message(value,error=false){const target=state?.setup_required&&step===1?$('setup-share-message'):$('setup-message');target.textContent=value;target.style.color=error?'#a12632':''}
const titles=['Telegram & artists','Storage settings','Preferences','Review & finish'];
let step=Math.max(0,['#setup-account','#setup-storage','#setup-preferences','#setup-finish'].indexOf(location.hash)),baseline=null,reachable=false,finishing=false;
const hashes=['#setup-account','#setup-storage','#setup-preferences','#setup-finish'];
function snapshot(){return JSON.stringify([...document.querySelectorAll('.configuration-content input,.configuration-content select')].filter(el=>el.id==='folder'||el.id==='storage-kind'||el.id==='storage-naming'||el.id==='storage-naming-template'||el.id==='mmf-beta-enabled'||el.id==='release-pad-destination'||el.closest('[data-setup-step="2"]')&&!el.closest('#mmf-account,#gumroad-account,#release-pad-picker')&&el.id!=='completion-sound'&&el.id!=='processing-name').map(el=>[el.id||el.dataset.dc,el.type==='checkbox'?el.checked:el.value]));}
window.setupWizard={snapshot};
function issues(){
 const result=(state?.missing_setup||[]).map(text=>({text,step:/Telegram|Table of Contents/.test(text)?0:/folder/.test(text)?1:2}));
 if($('save')?.disabled)result.push({text:'Wait for configuration to finish loading or saving.',step:2});
 if(!reachable)result.push({text:'Cannot verify setup. Check the connection to the manager.',step});
 if(baseline===null)result.push({text:'Wait for configuration to load successfully.',step:2});
 else if(snapshot()!==baseline)result.push({text:'You have unsaved settings. Save configuration in Preferences.',step:2});
 if(state?.source&&$('setup-toc').value.trim()!==state.source)result.push({text:'Import the Table of Contents link you entered, or restore the saved link.',step:0});
 if($('storage-kind')?.value==='network'&&!$('setup-share').hidden&&(['path','user','domain'].some((key,i)=>$('setup-share-'+key).value!==String(state?.share?.[['path','username','domain'][i]]||''))||$('setup-share-password').value))result.push({text:'Connect and save the network share details you entered.',step:1});
 return result;
}
function renderConsent(){
 const dialog=$('usage-consent');if(!dialog)return;
 if(!state||state.consent_required){
  if(state?.usage_notice)$('usage-consent-text').textContent=state.usage_notice;
  $('usage-consent-accept').disabled=!state?.consent_required||!$('usage-consent-check').checked;
  if(!dialog.open)dialog.showModal();
 }else if(dialog.open)dialog.close();
}
function renderWizard(){
 renderConsent();
 const guide=$('setup-toc-guide');if(guide)guide.hidden=!state||!!(state.source&&state.creators>0&&$('setup-toc').value.trim()===state.source);
 const imported=!!(state?.source&&state.creators>0);$('setup-import').textContent=imported?'Update artists':'Import artists';$('setup-import').classList.toggle('secondary',imported);
 if(!$('setup-review'))return;
 const active=!!state?.setup_required;
 $('setup-checklist').hidden=!active;$('setup-review').hidden=!active;$('setup-controls').hidden=!active;
 document.querySelectorAll('[data-setup-step]').forEach(el=>el.classList.toggle('setup-step-hidden',active&&Number(el.dataset.setupStep)!==step));
 document.querySelectorAll('[data-setup-normal]').forEach(el=>el.classList.toggle('setup-step-hidden',active));
 if(!active)return;
 $('setup-step-title').textContent=`Step ${step+1} of 4 · ${titles[step]}`;
 document.querySelectorAll('[data-setup-go]').forEach(el=>{if(Number(el.dataset.setupGo)===step)el.setAttribute('aria-current','step');else el.removeAttribute('aria-current')});
 $('setup-back').disabled=step===0||finishing;$('setup-next').hidden=step===3;$('setup-next').textContent=step===2?'Save and review':'Continue';$('setup-next').disabled=finishing||(step===2&&$('save').disabled);
 const missing=issues();$('setup-finish').disabled=finishing||missing.length>0;
 const signature=JSON.stringify(missing);
 if($('setup-missing').dataset.signature!==signature){$('setup-missing').dataset.signature=signature;$('setup-missing').replaceChildren(...missing.map(issue=>{const li=document.createElement('li');li.append(document.createTextNode(issue.text));const fix=document.createElement('button');fix.type='button';fix.className='secondary';fix.textContent='Review step '+(issue.step+1);fix.onclick=()=>showStep(issue.step);li.append(fix);return li}));}
 $('setup-review-summary').textContent=missing.length?'Setup is not finished. Complete the items below to unlock the manager.':'✓ All required settings are saved. Finish first-time configuration to unlock the manager.';
 $('setup-review-summary').classList.toggle('setup-ok',!missing.length);
}
function showStep(value){step=Math.max(0,Math.min(3,value));history.replaceState(null,'',hashes[step]);renderWizard();$('setup-step-title').focus();$('setup-checklist').scrollIntoView({block:'start',behavior:'smooth'});}
window.addEventListener('configuration-loaded',()=>{baseline=snapshot();renderWizard()});
window.addEventListener('configuration-saved',event=>{baseline=event.detail;refresh()});
document.addEventListener('input',renderWizard);document.addEventListener('change',renderWizard);
document.addEventListener('invalid',event=>{if(state?.setup_required){const panel=event.target.closest('[data-setup-step]');if(panel)showStep(Number(panel.dataset.setupStep))}},true);
document.addEventListener('DOMContentLoaded',()=>{
 $('usage-consent').addEventListener('cancel',event=>event.preventDefault());
 $('usage-consent-check').onchange=renderConsent;
 $('usage-consent-accept').onclick=async()=>{
  if(!$('usage-consent-check').checked)return;
  $('usage-consent-accept').disabled=true;
  try{state=await call('acknowledge',{accepted:true});$('usage-consent-error').textContent='';renderWizard()}
  catch(e){$('usage-consent-error').textContent=e.message;renderConsent()}
 };
 $('first-run').dataset.setupStep='0';
 document.querySelectorAll('[data-setup-go]').forEach(el=>el.onclick=()=>showStep(Number(el.dataset.setupGo)));
 $('setup-back').onclick=()=>showStep(step-1);
 $('setup-next').onclick=async()=>{if(step===2){const saved=await $('save').onclick();if(!saved)return;await refresh()}showStep(step+1)};
 $('setup-finish').onclick=async()=>{if(issues().length||finishing)return;finishing=true;renderWizard();$('setup-finish-status').textContent='Verifying settings…';try{await call('complete',{});location.href='/#artists'}catch(e){$('setup-finish-status').textContent=e.message;await refresh()}finally{finishing=false;renderWizard()}};
 renderWizard();
});

async function refresh(){try{state=await call('');reachable=true;window.dispatchEvent(new CustomEvent('initial-setup-state',{detail:state}));$('setup-toc').value||=state.source;$('setup-source-status').textContent=state.creators?`${state.creators} creators imported`:'';window.dispatchEvent(new CustomEvent('setup-state',{detail:state}));$('setup-share-path').value||=state.share?.path||'';$('setup-share-user').value||=state.share?.username||'';$('setup-share-domain').value||=state.share?.domain||'';if(state.share?.path&&!$('setup-share-message').textContent){$('setup-share-message').textContent='✓ Saved network share: '+state.share.path;$('setup-share-message').style.color='#21633f'}const labels={phone:'Phone number, including country code',code:'Telegram login code',password:'Telegram two-step verification password'};const prompt=labels[state.login];$('setup-answer-form').hidden=!prompt;$('setup-login').disabled=busy||!!prompt||state.login==='connecting';$('setup-login').textContent=state.login==='connected'?'Reconnect Telegram account':'Connect Telegram account';$('setup-login-status').classList.toggle('connected',state.login==='connected');$('setup-login-status').textContent=state.login==='connected'?'Telegram account connected'+(state.account?.name?' · '+state.account.name:'')+(state.account?.username?' (@'+state.account.username+')':''):state.login==='failed'?'Sign-in failed or timed out. Please try again.':state.login==='connecting'?'Connecting to Telegram…':'';if(prompt){$('setup-answer-label').textContent=prompt;$('setup-answer').type=state.login==='phone'?'tel':'password'}renderWizard()}catch(e){reachable=false;renderWizard();message(e.message,true)}}
$('setup-login').onclick=async()=>{busy=true;try{await call('login',{});message('Follow the sign-in prompts below.')}catch(e){message(e.message,true)}finally{busy=false;refresh()}};
$('setup-answer-form').onsubmit=async e=>{e.preventDefault();const value=$('setup-answer').value;$('setup-answer').value='';try{await call('answer',{value,challenge:state.challenge})}catch(e){message(e.message,true)}refresh()};
$('setup-source-form').onsubmit=async e=>{e.preventDefault();$('setup-import').disabled=true;message('Reading the Table of Contents…');try{const d=await call('source',{url:$('setup-toc').value});message(`Imported ${d.creators} creators. You can now select artists.`)}catch(e){message(e.message,true)}finally{$('setup-import').disabled=false;refresh()}};
document.addEventListener('DOMContentLoaded',()=>{$('setup-share-form').onsubmit=async e=>{
 e.preventDefault();const button=$('setup-share-connect'),password=$('setup-share-password'),status=$('setup-share-message');
 const report=(text,error=false)=>{status.textContent=text;status.style.color=error?'#a12632':''};
 let path=$('setup-share-path').value;
 if(!$('setup-share-ip-panel').hidden){
  const ip=$('setup-share-ip').value.trim(),parts=ip.split('.');
  if(parts.length!==4||parts.some(part=>!/^\d{1,3}$/.test(part)||Number(part)>255||(part.length>1&&part.startsWith('0')))){report('Enter a valid NAS LAN IPv4 address, such as 192.168.1.20.',true);$('setup-share-ip').focus();return}
  path=path.replace(/^(\\\\)[^\\]+/,(_,prefix)=>prefix+ip);
 }
 button.disabled=true;report('Finding the NAS and connecting to the network share…');
 try{await call('share',{path,username:$('setup-share-user').value,password:password.value,domain:$('setup-share-domain').value});password.value='';report('Connected. Storage settings saved. Reloading settings…');location.reload()}
 catch(e){report(e.message,true);if(e.code==='nas_resolution_required'){$('setup-share-ip-panel').hidden=false;$('setup-share-ip').focus()}status.scrollIntoView({block:'nearest',behavior:'smooth'})}
 finally{button.disabled=false}
};$('setup-share-path').addEventListener('input',()=>{$('setup-share-ip-panel').hidden=true;$('setup-share-ip').value=''});});

refresh();setInterval(refresh,2000);
})();
