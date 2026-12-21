(() => {
  const map = L.map('team-map').setView([20.5937,78.9629],5);
  L.tileLayer('https://{s}.tile.openstreetmap.org/{z}/{x}/{y}.png',{maxZoom:19,attribution:'© OpenStreetMap contributors'}).addTo(map);
  const markers=new Map(),list=document.getElementById('employee-list');
  const esc=s=>String(s??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
  const time=s=>s?new Date(s).toLocaleTimeString([],{hour:'2-digit',minute:'2-digit',second:'2-digit'}):'No location yet';
  function icon(color){return L.divIcon({className:'',html:`<div class="marker-pin" style="background:${color}"></div>`,iconSize:[27,27],iconAnchor:[13,13]})}
  function render(items,serverTime){
    const live=items.filter(x=>x.status==='Live location').length;
    document.getElementById('sharing-count').textContent=`${live} / ${items.length}`;
    document.getElementById('updated-at').textContent=time(serverTime);list.replaceChildren();
    for(const p of items){const has=Number.isFinite(p.latitude)&&Number.isFinite(p.longitude),on=p.status==='Live location';
      const card=document.createElement('article');card.className='employee-card';
      card.innerHTML=`<div class="employee-top"><span class="employee-name">${esc(p.name)}</span><span class="badge ${on?'badge-green':(p.sharing?'badge-red':'badge-gray')}"><i></i>${on?'Live':(p.sharing?'Offline':'Not sharing')}</span></div><div class="employee-meta">${has?`${p.latitude.toFixed(6)}, ${p.longitude.toFixed(6)} · ±${Math.round(p.accuracy_m||0)} m`:'No position received yet'}<br>Last location: ${esc(time(p.location_at))}</div><div class="employee-actions">${has?`<a href="${esc(p.map_url)}" target="_blank" rel="noopener">Open in Google Maps ↗</a><button class="text-button" data-id="${p.id}">Show travel line</button>`:''}</div>`;list.append(card);
      if(has){const color=on?'#15966b':'#d4474f',popup=`<strong>${esc(p.name)}</strong><br>${esc(p.status)}<br>${esc(time(p.location_at))}<br>±${Math.round(p.accuracy_m||0)} m`;
        if(markers.has(p.id))markers.get(p.id).setLatLng([p.latitude,p.longitude]).setIcon(icon(color)).setPopupContent(popup);else markers.set(p.id,L.marker([p.latitude,p.longitude],{icon:icon(color)}).addTo(map).bindPopup(popup));}}
    list.querySelectorAll('.text-button').forEach(b=>b.addEventListener('click',async()=>{try{const r=await fetch(`/api/history/${b.dataset.id}`,{cache:'no-store'});if(!r.ok)return;const points=await r.json();if(points.length){const line=L.polyline(points.map(x=>[x.lat,x.lng]),{color:'#146d68',weight:4}).addTo(map);map.fitBounds(line.getBounds(),{padding:[30,30]})}}catch(_){}}));
    if(!window._fitOnce&&live){const points=items.filter(x=>x.status==='Live location'&&Number.isFinite(x.latitude));if(points.length){map.fitBounds(points.map(x=>[x.latitude,x.longitude]),{padding:[30,30],maxZoom:14});window._fitOnce=true}}
  }
  async function refresh(){try{const r=await fetch('/api/team',{cache:'no-store'});if(!r.ok)throw Error();const d=await r.json();render(d.employees,d.server_time)}catch(_){document.getElementById('updated-at').textContent='Connection issue'}}
  document.getElementById('fit-map').addEventListener('click',()=>{const p=[...markers.values()].map(x=>x.getLatLng());if(p.length)map.fitBounds(p,{padding:[30,30],maxZoom:14})});refresh();setInterval(refresh,window.DECMOBILE_CONFIG.refreshMs);
})();
