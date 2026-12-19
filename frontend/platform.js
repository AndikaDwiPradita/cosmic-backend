(() => {
  const root = document.getElementById("platformContent");
  const notice = document.getElementById("platformNotice");
  const esc = value => String(value ?? "").replace(/[&<>"']/g, ch => ({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#39;"}[ch]));
  const el = (tag, text, cls) => { const node=document.createElement(tag); if(text!==undefined)node.textContent=text; if(cls)node.className=cls; return node; };
  const fmt = value => value == null ? "—" : Number(value).toLocaleString("id-ID");
  const date = value => value ? new Date(value).toLocaleString("id-ID") : "Never";
  function panel(title, subtitle) {
    const box=el("section",undefined,"panel platform-panel");
    const head=el("div",undefined,"panel-head");
    const info=el("div"); info.append(el("h2",title),el("p",subtitle));
    head.append(info); box.append(head); return box;
  }
  function table(headers, rows) {
    const wrap=el("div",undefined,"grid-wrap");
    const tbl=el("table",undefined,"data-grid");
    const thead=el("thead"), hr=el("tr");
    headers.forEach(h=>hr.append(el("th",h)));
    thead.append(hr); const tbody=el("tbody");
    if(!rows.length){const tr=el("tr"),td=el("td","No records yet.","muted");td.colSpan=headers.length;tr.append(td);tbody.append(tr);}
    rows.forEach(row=>{const tr=el("tr");row.forEach(value=>{const td=el("td"); if(value instanceof Node)td.append(value);else td.textContent=value==null?"—":String(value);tr.append(td);});tbody.append(tr);});
    tbl.append(thead,tbody);wrap.append(tbl);return wrap;
  }
  async function api(path, options) { return window.cosmicApi(path, options); }
  function setNotice(message, error=false){notice.textContent=message;notice.classList.toggle("error",error);}
  async function load() {
    const project=window.cosmicGetProject?.();
    if(!project){root.textContent="Choose a project first.";return;}
    document.getElementById("platformProjectLabel").textContent=project.name+" · "+project.region+" · Project control plane";
    root.innerHTML='<div class="panel"><div class="empty"><strong>Loading project resources…</strong></div></div>';
    const base="/api/projects/"+project.id;
    const results=await Promise.allSettled([
      api(base+"/monitoring/overview?hours=24"),
      api(base+"/monitoring/audit?limit=20&offset=0"),
      api(base+"/storage/buckets"),
      api(base+"/functions"),
      api(base+"/api-keys")
    ]);
    const value=(i,fallback)=>results[i].status==="fulfilled"?results[i].value:fallback;
    const errors=results.map((r,i)=>r.status==="rejected"?["Monitoring","Audit","Storage","Functions","API keys"][i]+": "+r.reason.message:null).filter(Boolean);
    root.replaceChildren();
    const overview=value(0,{api:{},functions:{}});
    const metrics=el("div",undefined,"stats platform-stats");
    [[ "API requests (24h)",fmt(overview.api?.requests)],["HTTP 5xx",fmt(overview.api?.server_errors)],["Avg. latency",overview.api?.average_duration_ms==null?"—":overview.api.average_duration_ms+" ms"],["Function calls",fmt(overview.functions?.invocations)]].forEach(([label,val])=>{const card=el("article");card.append(el("span",label),el("strong",val),el("small","Live project metrics"));metrics.append(card);});
    root.append(metrics);
    const keys=value(4,{keys:[]}).keys||[];
    const keyPanel=panel("API keys","Project-scoped credentials · raw values are never shown again.");
    const create=el("button","＋ Create API key","small-primary");create.type="button";create.onclick=async()=>{
      const name=prompt("API key name:");if(name===null||!name.trim())return;
      try{const result=await api(base+"/api-keys",{method:"POST",body:JSON.stringify({name:name.trim(),scopes:["read","write"],rate_limit_per_minute:120})});alert("COPY THIS KEY NOW — it will not be shown again:\n\n"+result.key);await load();}
      catch(e){setNotice(e.message,true);}
    };keyPanel.querySelector(".panel-head").append(create);
    keyPanel.append(table(["Name","Prefix","Scopes","Last used","Status","Action"],keys.map(k=>{
      const status=k.revoked_at?"Revoked":k.expires_at&&new Date(k.expires_at)<new Date()?"Expired":"Active";
      const action=el("button",k.revoked_at?"Revoked":"Revoke","danger-button");action.disabled=!!k.revoked_at;action.onclick=async()=>{if(!confirm("Revoke API key "+k.name+"?"))return;try{await api(base+"/api-keys/"+k.id,{method:"DELETE"});await load();}catch(e){setNotice(e.message,true);}};
      return [k.name,k.prefix,(k.scopes||[]).join(", "),date(k.last_used_at),status,action];
    })));
    root.append(keyPanel);
    const storage=value(2,{buckets:[]}).buckets||[];
    const storagePanel=panel("Object Storage","Logical buckets and metadata in the selected project.");
    const addBucket=el("button","＋ New bucket","small-primary");addBucket.type="button";addBucket.onclick=async()=>{const name=prompt("Bucket name (lowercase letters, numbers, hyphens):");if(name===null||!name.trim())return;try{await api(base+"/storage/buckets",{method:"POST",body:JSON.stringify({name:name.trim()})});await load();}catch(e){setNotice(e.message,true);}};
    storagePanel.querySelector(".panel-head").append(addBucket);
    storagePanel.append(table(["Bucket","Objects","Total size","Created"],storage.map(b=>[b.name,fmt(b.object_count),fmt(b.size_bytes)+" bytes",date(b.created_at)])));
    root.append(storagePanel);
    const functions=value(3,{functions:[]}).functions||[];
    const functionPanel=panel("Edge Functions","Project functions and deployment state.");
    functionPanel.append(table(["Name","Slug","Status","Updated"],functions.map(f=>[f.name,f.slug,f.enabled?"Enabled":"Disabled",date(f.updated_at)])));
    root.append(functionPanel);
    const events=value(1,{events:[]}).events||[];
    const auditPanel=panel("Audit trail","Recent project mutations. Request bodies and credentials are not stored.");
    auditPanel.append(table(["Time","Actor","Action","Resource","HTTP"],events.map(e=>[date(e.created_at),e.actor_type,e.action,e.resource,e.status_code])));
    root.append(auditPanel);
    const backupPanel=panel("Backup & recovery","Encrypted database backups run through a separate Railway Cron worker.");
    backupPanel.append(el("p","Restore is intentionally operator-triggered and must target a separate database first."));
    const docs=el("a","Backup and restore runbook ↗");docs.href="https://github.com/AndikaDwiPradita/cosmic-backend/blob/main/docs/phase-10-backups.md";docs.target="_blank";docs.rel="noopener noreferrer";docs.className="platform-doc-link";backupPanel.append(docs);root.append(backupPanel);
    const realtimePanel=panel("Realtime & developer docs","WebSocket broadcasts use the project API key as a WebSocket subprotocol.");
    realtimePanel.append(el("p","Connect to /v1/realtime/{project_id}?channel={channel}; offer cosmic-realtime and your cos_live_ key as subprotocols. Read scope is required to connect; write scope is required to publish."));
    root.append(realtimePanel);
    if(errors.length)setNotice("Some modules could not load: "+errors.join(" · "),true);else setNotice("All project modules loaded.");
  }
  window.loadPlatformDashboard=load;
  document.getElementById("platformRefresh")?.addEventListener("click",load);
})();
