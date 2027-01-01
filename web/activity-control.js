(()=>{
const button=document.getElementById('master-activity'),label=document.getElementById('master-activity-state');let busy=false,current=true;
window.activitiesEnabled=false;
function render(state){const changed=window.activitiesEnabled!==state.enabled;current=state.enabled;window.activitiesEnabled=current;button.setAttribute('aria-pressed',String(current));button.classList.toggle('activities-off',!current);label.textContent=current?'ON':state.stopping?'STOPPING…':'OFF';button.title=state.error||(current?'Pause checks, downloads, uploads and processing for travel.':'Enable activities. Paused jobs can be resumed from their queues.');button.disabled=!!state.stopping;if(changed){window.dispatchEvent(new CustomEvent('activity-control-changed',{detail:state}));window.dispatchEvent(new Event('availability-config-saved'));}}
async function refresh(){if(busy)return;try{const response=await fetch('/api/activity-control',{cache:'no-store'});if(!response.ok)throw Error();render(await response.json())}catch{button.title='Activity control unavailable; restart the manager to activate it.';button.disabled=true}}
button.onclick=async()=>{if(busy)return;busy=true;button.disabled=true;try{const response=await fetch('/api/activity-control',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({enabled:!current})});const state=await response.json();if(!response.ok)throw Error(state.error||'Activity control failed');render(state)}catch(error){button.title=error.message;button.disabled=false}finally{busy=false}};
refresh();setInterval(refresh,2000);
})();
