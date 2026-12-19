const API_BASE_URL = "https://cosmic-backend-api-production.up.railway.app";
let accessToken = null;
let authMode = "login";
const $ = id => document.getElementById(id);
const state = { projects: [], project: null, tab: "tables", tables: [], table: null, columns: [], rows: [], offset: 0, limit: 50, total: 0, editingRow: null, search: "" };
const dialogs = ["settingsDialog","projectDialog","tableDialog","columnDialog","rowDialog"].reduce((o,id)=>(o[id]=$(id),o),{});
const $api = async (path, options={}) => {
  const headers = {"Content-Type":"application/json", ...(options.headers||{})};
  if (accessToken) headers.Authorization = "Bearer " + accessToken;
  const proxyUrl = "/api/proxy?path=" + encodeURIComponent(path);
  const response = await fetch(proxyUrl, {...options, headers});
  if (response.status === 401 && !path.startsWith("/api/auth/") && accessToken) {
    accessToken = null;
    try { const refreshed = await fetch("/api/proxy?path="+encodeURIComponent("/api/auth/refresh"), {method:"POST",headers:{"Content-Type":"application/json"}}); if(refreshed.ok){const data=await refreshed.json();accessToken=data.access_token;headers.Authorization="Bearer "+accessToken;const retry=await fetch(proxyUrl,{...options,headers});if(retry.status===204)return null;const retryBody=await retry.json().catch(()=>({}));if(!retry.ok)throw new Error(retryBody.detail||"Request failed ("+retry.status+")");return retryBody;} } catch {}
    showAuthGate(); throw new Error("Sesi berakhir. Silakan login kembali.");
  }
  if (response.status === 204) return null;
  let body = {};
  try { body = await response.json(); } catch {}
  if (!response.ok) throw new Error(body.detail || ("Request failed ("+response.status+")"));
  return body;
};
window.cosmicApi = $api;
window.cosmicGetProject = () => state.project;
const esc = value => String(value ?? "").replace(/[&<>"']/g, ch => ({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#39;"}[ch]));
function showNotice(message, error=false) {
  const el=$("projectNotice"); if(!el)return;
  el.textContent=message; el.classList.toggle("error",error);
}
function setBusy(button,busy,label) {
  if(!button)return;
  if(busy){button.dataset.oldText=button.textContent;button.textContent=label||"Working…";button.disabled=true;}
  else{button.textContent=button.dataset.oldText||button.textContent;button.disabled=false;}
}
function showPage(page, updateHash=true) {
  const valid=["overview","projects","workspace","platform"].includes(page)?page:"overview";
  document.querySelectorAll(".app-page").forEach(el=>{const active=el.dataset.page===valid;el.hidden=!active;el.classList.toggle("active",active);});
  document.querySelectorAll(".sidebar [data-nav]").forEach(link=>{
    const active=(valid==="workspace" && ((state.tab==="tables"&&link.dataset.nav==="tables")||(state.tab==="sql"&&link.dataset.nav==="sql"))) || (valid!=="workspace"&&link.dataset.nav===valid);
    link.classList.toggle("active",active);
  });
  $("breadcrumb").innerHTML="Workspace　/　<b>"+(valid==="workspace"?(state.project?.name||"Project"):(valid==="projects"?"Projects":valid==="platform"?"Platform":"Overview"))+"</b>";
  $("sidebar").classList.remove("open");
  if(updateHash&&location.hash!=="#"+valid)history.pushState({page:valid},"","#"+valid);
  if(valid==="projects")renderProjects();
  if(valid==="workspace"&&state.project)loadTables();
  if(valid==="platform")window.loadPlatformDashboard?.();
}
function setWorkspaceTab(tab) {
  state.tab=tab==="sql"?"sql":"tables";
  $("tableEditor").hidden=state.tab!=="tables";
  $("sqlEditor").hidden=state.tab!=="sql";
  document.querySelectorAll("[data-tab]").forEach(b=>b.classList.toggle("active",b.dataset.tab===state.tab));
  document.querySelectorAll(".sidebar [data-nav]").forEach(link=>link.classList.toggle("active",link.dataset.nav===state.tab));
  if(location.hash!=="#workspace")history.pushState({page:"workspace"},"","#workspace");
  if(state.tab==="sql")renderHistory();
}
function openProject(project) {
  state.project=project;
  setWorkspaceTab(state.tab);
  try{localStorage.setItem("cosmic_backend_active_project",project.id);}catch{}
  $("workspaceProjectName").textContent=project.name;
  $("workspaceProjectMeta").textContent=project.region+" · PostgreSQL isolated schema";
  $("workspaceFooter").textContent=project.name+" · project database";
  $("schemaBadge").textContent="project_"+project.id.replaceAll("-","");
  $("sqlSchemaLabel").textContent=$("schemaBadge").textContent;
  showPage("workspace");
}
async function renderProjects() {
  const list=$("projectList"); if(!list)return;
  list.innerHTML='<div class="empty"><strong>Loading projects…</strong></div>';
  try {
    const projects=await $api("/api/projects"); state.projects=projects;
    $("projectCount").textContent=projects.length; $("schemaCount").textContent=projects.length;
    $("projectPageCount").textContent=projects.length+" PROJECT"+(projects.length===1?"":"S");
    if(!projects.length){list.className="empty";list.innerHTML='<b>◫</b><strong>Belum ada project</strong><p>Buat project pertama untuk memulai.</p><button id="emptyCreateButton" class="primary">Create a project</button>';$("emptyCreateButton").onclick=openProjectDialog;return;}
    list.className="project-cards";
    list.innerHTML=projects.map(p=>'<article class="project-card" data-id="'+p.id+'"><div class="project-card-icon">◫</div><div class="project-card-info"><strong class="p-name"></strong><small class="p-meta"></small><span class="schema-chip">POSTGRESQL · ISOLATED SCHEMA</span></div><div class="project-card-actions"><button class="open-project primary">Open project ↗</button><button class="rename-project secondary">Rename</button><button class="delete-project danger-button">Delete</button></div></article>').join("");
    list.querySelectorAll(".project-card").forEach((el,index)=>{
      const p=projects[index]; el.querySelector(".p-name").textContent=p.name;
      el.querySelector(".p-meta").textContent=p.region+" · Created "+new Date(p.created_at).toLocaleDateString("id-ID");
      el.querySelector(".open-project").onclick=()=>openProject(p);
      el.querySelector(".rename-project").onclick=async()=>{
        const name=prompt("Nama project baru:",p.name);if(name===null)return;
        if(!name.trim()){showNotice("Nama project tidak boleh kosong.",true);return;}
        try{await $api("/api/projects/"+p.id,{method:"PUT",body:JSON.stringify({name:name.trim(),region:p.region})});showNotice("Project berhasil diperbarui.");if(state.project?.id===p.id){state.project={...p,name:name.trim()};$("workspaceProjectName").textContent=state.project.name;$("breadcrumb").innerHTML="Workspace　/　<b>"+state.project.name+"</b>";}await renderProjects();}catch(e){showNotice(e.message,true);}
      };
      el.querySelector(".delete-project").onclick=async()=>{
        if(!confirm('Hapus project "'+p.name+'" beserta seluruh tabel dan datanya? Tindakan ini tidak dapat dibatalkan.'))return;
        try{await $api("/api/projects/"+p.id,{method:"DELETE"});showNotice("Project dan schema database berhasil dihapus.");if(state.project?.id===p.id){state.project=null;try{localStorage.removeItem("cosmic_backend_active_project")}catch{}showPage("projects");}await renderProjects();}catch(e){showNotice(e.message,true);}
      };
    });
  } catch(e) {
    $("projectCount").textContent="—";$("schemaCount").textContent="—";
    list.className="empty";list.innerHTML='<b>!</b><strong>Project belum dapat dimuat</strong><p class="error-text"></p><button id="retryProjects" class="secondary">Try again</button>';
    list.querySelector(".error-text").textContent=e.message;$("retryProjects").onclick=renderProjects;showNotice(e.message,true);
  }
}
function openProjectDialog(){$("projectName").value="";dialogs.projectDialog.showModal();$("projectName").focus();}
$("newProjectButton").onclick=openProjectDialog;$("addProjectButton").onclick=openProjectDialog;
$("cancelProject").onclick=()=>dialogs.projectDialog.close();
$("projectForm").onsubmit=async e=>{
  e.preventDefault();const button=e.submitter;setBusy(button,true,"Creating…");
  try{const project=await $api("/api/projects",{method:"POST",body:JSON.stringify({name:$("projectName").value.trim(),region:$("projectRegion").value})});dialogs.projectDialog.close();showNotice("Project dibuat dan schema database berhasil disiapkan.");await renderProjects();openProject(project);}
  catch(err){alert(err.message);}finally{setBusy(button,false);}
};
$("settingsButton").onclick=()=>dialogs.settingsDialog.showModal();
$("menuButton").onclick=()=>$("sidebar").classList.toggle("open");
$("backProjects").onclick=()=>showPage("projects");
document.querySelectorAll(".sidebar [data-nav]").forEach(link=>link.addEventListener("click",e=>{
  e.preventDefault();const nav=link.dataset.nav;
  if(nav==="overview"||nav==="projects"){showPage(nav);return;}
  if(nav==="platform"){if(!state.project){showNotice("Pilih project terlebih dahulu untuk membuka Platform.");showPage("projects");return;}showPage("platform");return;}
  if(!state.project){showNotice("Pilih atau buat project terlebih dahulu.");showPage("projects");return;}
  setWorkspaceTab(nav);showPage("workspace");
}));
document.querySelectorAll("[data-go]").forEach(link=>link.addEventListener("click",e=>{e.preventDefault();showPage(link.dataset.go)}));
window.addEventListener("popstate",()=>showPage(location.hash==="#projects"?"projects":location.hash==="#workspace"?"workspace":location.hash==="#platform"?"platform":"overview",false));
document.addEventListener("click",e=>{if(innerWidth<=700&&!$("sidebar").contains(e.target)&&!$("menuButton").contains(e.target))$("sidebar").classList.remove("open");});
document.querySelectorAll("[data-tab]").forEach(button=>button.onclick=()=>setWorkspaceTab(button.dataset.tab));

async function loadTables() {
  if(!state.project)return;
  $("tableList").innerHTML='<div class="muted">Loading tables…</div>';
  try {
    const data=await $api("/api/projects/"+state.project.id+"/database/tables");state.tables=data.tables||[];
    $("tableCount").textContent=state.tables.length+" table"+(state.tables.length===1?"":"s");
    if(!state.tables.length){$("tableList").innerHTML='<div class="table-list-empty">No tables yet.<br><small>Create your first table.</small></div>';state.table=null;showTableEmpty();return;}
    $("tableList").innerHTML=state.tables.map(t=>'<button class="table-list-item" data-table="'+encodeURIComponent(t.name)+'"><span>▤</span><b></b><small></small></button>').join("");
    $("tableList").querySelectorAll(".table-list-item").forEach((el,i)=>{const t=state.tables[i];el.querySelector("b").textContent=t.name;el.querySelector("small").textContent=t.columns.length+" columns";el.classList.toggle("active",state.table?.name===t.name);el.onclick=()=>selectTable(t.name);});
    if(state.table&&state.tables.some(t=>t.name===state.table.name))await selectTable(state.table.name);
    else await selectTable(state.tables[0].name);
  } catch(e){$("tableList").innerHTML='<div class="error-text">'+e.message+'</div>';showTableEmpty();}
}
function showTableEmpty(){document.querySelector(".table-empty").hidden=false;$("tableDetail").hidden=true;}
async function selectTable(name) {
  const table=state.tables.find(t=>t.name===name);if(!table)return;
  state.table=table;state.columns=table.columns;state.offset=0;
  document.querySelectorAll(".table-list-item").forEach(el=>el.classList.toggle("active",decodeURIComponent(el.dataset.table)===name));
  document.querySelector(".table-empty").hidden=true;$("tableDetail").hidden=false;
  $("activeTableName").textContent=name;$("activeTableMeta").textContent=table.columns.length+" columns · "+(table.primary_key?.length? "Primary key: "+table.primary_key.join(", "):"No primary key");
  $("rowSearch").value="";state.search="";await loadRows();
}
async function loadRows() {
  if(!state.project||!state.table)return;
  $("gridBody").innerHTML='<tr><td class="muted">Loading rows…</td></tr>';
  try {
    const params=new URLSearchParams({limit:String(state.limit),offset:String(state.offset)});if(state.search)params.set("search",state.search);
    const data=await $api("/api/projects/"+state.project.id+"/database/tables/"+encodeURIComponent(state.table.name)+"/rows?"+params);
    state.columns=data.columns;state.rows=data.rows;state.total=data.total;renderGrid();
  }catch(e){$("gridBody").innerHTML='<tr><td class="error-text">'+e.message+'</td></tr>';}
}
function renderGrid() {
  const primary=state.table.primary_key||[];
  $("gridHead").innerHTML="<tr>"+state.columns.map(c=>'<th><div class="column-heading"><span>'+esc(c.name)+'</span><div><button class="edit-column" title="Edit column">✎</button><button class="drop-column" title="Drop column">×</button></div></div><small>'+esc(c.type)+'</small></th>').join("")+(primary.length===1?"<th>Actions</th>":"")+"</tr>";
  $("gridHead").querySelectorAll("th").forEach((th,index)=>{
    const column=state.columns[index];if(!column)return;
    th.querySelector(".edit-column").onclick=()=>alterColumn(column);
    th.querySelector(".drop-column").onclick=()=>dropColumn(column);
  });
  if(!state.rows.length){$("gridBody").innerHTML='<tr><td class="muted" colspan="'+(state.columns.length+(primary.length===1?1:0))+'">No rows found. Insert your first row.</td></tr>';}
  else {
    $("gridBody").innerHTML=state.rows.map((row,index)=>"<tr>"+state.columns.map(c=>'<td><span class="cell-value"></span></td>').join("")+(primary.length===1?'<td class="row-actions"><button class="edit-row secondary">Edit</button><button class="delete-row danger-button">Delete</button></td>':"")+"</tr>").join("");
    $("gridBody").querySelectorAll("tr").forEach((tr,index)=>{
      const row=state.rows[index];tr.querySelectorAll(".cell-value").forEach((el,colIndex)=>{const value=row[state.columns[colIndex].name];el.textContent=value===null?"NULL":typeof value==="object"?JSON.stringify(value):String(value);el.title=el.textContent;});
      if(primary.length===1){tr.querySelector(".edit-row").onclick=()=>openRowDialog(row);tr.querySelector(".delete-row").onclick=()=>deleteRow(row);}
    });
  }
  $("rowSummary").textContent=(state.total?state.offset+1:0)+"–"+Math.min(state.offset+state.rows.length,state.total)+" of "+state.total+" rows";
  $("prevRows").disabled=state.offset===0;$("nextRows").disabled=state.offset+state.limit>=state.total;
}
$("createTableButton").onclick=$("createFirstTable").onclick=()=>{dialogs.tableDialog.showModal();$("newTableName").focus();};
$("cancelTable").onclick=()=>dialogs.tableDialog.close();
$("tableForm").onsubmit=async e=>{
  e.preventDefault();const button=e.submitter;setBusy(button,true,"Creating…");
  try{
    const payload={name:$("newTableName").value.trim(),columns:[{name:$("newColumnName").value.trim(),type:$("newColumnType").value,nullable:!$("newColumnPrimary").checked,primary_key:$("newColumnPrimary").checked}]};
    await $api("/api/projects/"+state.project.id+"/database/tables",{method:"POST",body:JSON.stringify(payload)});
    dialogs.tableDialog.close();$("newTableName").value="";await loadTables();await selectTable(payload.name);
  }catch(err){alert(err.message);}finally{setBusy(button,false);}
};
$("deleteTableButton").onclick=async()=>{
  if(!state.table||!confirm('Delete table "'+state.table.name+'" and all of its rows?'))return;
  try{await $api("/api/projects/"+state.project.id+"/database/tables/"+encodeURIComponent(state.table.name),{method:"DELETE"});state.table=null;await loadTables();}catch(e){alert(e.message);}
};
$("addColumnButton").onclick=()=>dialogs.columnDialog.showModal();
async function alterColumn(column){
  const newName=prompt("Nama kolom:",column.name);if(newName===null)return;
  const newType=prompt("Tipe baru (kosong = tidak diubah):", "");
  if(newType===null)return;
  const nullable=prompt("Nullable? ketik true / false (kosong = tidak diubah):","");
  if(nullable===null)return;
  const payload={};
  if(newName.trim()!==column.name)payload.new_name=newName.trim();
  if(newType.trim())payload.type=newType.trim().toLowerCase();
  if(nullable.trim()){if(!["true","false"].includes(nullable.trim().toLowerCase())){alert("Isi nullable dengan true atau false.");return;}payload.nullable=nullable.trim().toLowerCase()==="true";}
  if(!Object.keys(payload).length)return;
  try{await $api("/api/projects/"+state.project.id+"/database/tables/"+encodeURIComponent(state.table.name)+"/columns/"+encodeURIComponent(column.name),{method:"PATCH",body:JSON.stringify(payload)});await loadTables();}
  catch(e){alert(e.message);}
}
async function dropColumn(column){
  if(!confirm('Drop column "'+column.name+'"? Data pada kolom ini akan hilang.'))return;
  try{await $api("/api/projects/"+state.project.id+"/database/tables/"+encodeURIComponent(state.table.name)+"/columns/"+encodeURIComponent(column.name),{method:"DELETE"});await loadTables();}
  catch(e){alert(e.message);}
}
$("cancelColumn").onclick=()=>dialogs.columnDialog.close();
$("columnForm").onsubmit=async e=>{
  e.preventDefault();const button=e.submitter;setBusy(button,true,"Adding…");
  try{
    const payload={name:$("columnName").value.trim(),type:$("columnType").value,nullable:$("columnNullable").checked,primary_key:false};
    await $api("/api/projects/"+state.project.id+"/database/tables/"+encodeURIComponent(state.table.name)+"/columns",{method:"POST",body:JSON.stringify(payload)});
    dialogs.columnDialog.close();await loadTables();
  }catch(err){alert(err.message);}finally{setBusy(button,false);}
};
$("addRowButton").onclick=()=>openRowDialog(null);
function openRowDialog(row) {
  state.editingRow=row;$("rowDialogTitle").textContent=row?"Edit row":"Insert row";
  $("rowFields").innerHTML=state.columns.map(c=>{
    const value=row?.[c.name];let field;
    if(c.type.toLowerCase().includes("json"))field='<textarea data-col="'+esc(c.name)+'" rows="3" placeholder="JSON value"></textarea>';
    else if(c.type.toLowerCase().includes("bool"))field='<select data-col="'+esc(c.name)+'"><option value="">NULL / default</option><option value="true">true</option><option value="false">false</option></select>';
    else field='<input data-col="'+esc(c.name)+'" '+(c.primary_key&&row?'readonly':'')+' placeholder="'+esc(c.type)+'">';
    return '<label>'+esc(c.name)+' <small>'+esc(c.type)+(c.nullable?" · nullable":"")+'</small>'+field+'</label>';
  }).join("");
  $("rowFields").querySelectorAll("[data-col]").forEach(el=>{
    const c=state.columns.find(x=>x.name===el.dataset.col),value=row?.[c.name];
    if(value!==undefined&&value!==null)el.value=typeof value==="object"?JSON.stringify(value):String(value);
    if(c.primary_key&& !row && c.type.toLowerCase().includes("uuid")){el.placeholder="Auto-generated if default exists";}
  });
  dialogs.rowDialog.showModal();
}
$("cancelRow").onclick=()=>dialogs.rowDialog.close();
$("rowForm").onsubmit=async e=>{
  e.preventDefault();const data={};
  for(const el of $("rowFields").querySelectorAll("[data-col]")){
    const col=state.columns.find(c=>c.name===el.dataset.col),raw=el.value.trim();
    if(raw===""){if(!state.editingRow)continue;data[col.name]=null;continue;}
    if(col.type.toLowerCase().includes("json")){try{data[col.name]=JSON.parse(raw);}catch{alert("JSON tidak valid pada kolom "+col.name);return;}}
    else if(col.type.toLowerCase().includes("bool"))data[col.name]=raw==="true";
    else if(/int|numeric|double|real/i.test(col.type))data[col.name]=Number(raw);
    else data[col.name]=raw;
  }
  const button=e.submitter;setBusy(button,true,"Saving…");
  try{
    if(state.editingRow){const key=state.table.primary_key[0];const id=state.editingRow[key];await $api("/api/projects/"+state.project.id+"/database/tables/"+encodeURIComponent(state.table.name)+"/rows/"+encodeURIComponent(id),{method:"PATCH",body:JSON.stringify({data})});}
    else await $api("/api/projects/"+state.project.id+"/database/tables/"+encodeURIComponent(state.table.name)+"/rows",{method:"POST",body:JSON.stringify({data})});
    dialogs.rowDialog.close();await loadRows();
  }catch(err){alert(err.message);}finally{setBusy(button,false);}
};
async function deleteRow(row){
  const key=state.table.primary_key[0];if(!confirm("Delete this row?"))return;
  try{await $api("/api/projects/"+state.project.id+"/database/tables/"+encodeURIComponent(state.table.name)+"/rows/"+encodeURIComponent(row[key]),{method:"DELETE"});await loadRows();}catch(e){alert(e.message);}
}
$("prevRows").onclick=()=>{state.offset=Math.max(0,state.offset-state.limit);loadRows();};
$("nextRows").onclick=()=>{state.offset+=state.limit;loadRows();};
$("refreshRows").onclick=loadRows;
let searchTimer;
$("rowSearch").addEventListener("input",()=>{clearTimeout(searchTimer);searchTimer=setTimeout(()=>{state.search=$("rowSearch").value.trim();state.offset=0;loadRows();},350);});

function highlightSQL(){
  const source=$("sqlInput").value;
  const pattern=/'(?:''|[^'])*'|"(?:""|[^"])*"|\b(?:SELECT|FROM|WHERE|AND|OR|NOT|NULL|IS|IN|LIKE|ILIKE|AS|ON|JOIN|LEFT|RIGHT|INNER|OUTER|ORDER|BY|GROUP|HAVING|LIMIT|OFFSET|INSERT|INTO|VALUES|UPDATE|SET|DELETE|RETURNING|CREATE|TABLE|DROP|TRUNCATE|PRIMARY|KEY|FOREIGN|REFERENCES|DEFAULT|UNIQUE|ALTER|ADD|COLUMN|CASCADE|ASC|DESC|DISTINCT|COUNT|SUM|AVG|MIN|MAX|TRUE|FALSE|CURRENT_SCHEMA)\b|\b\d+(?:\.\d+)?\b/gi;
  let html="",last=0;
  for(const match of source.matchAll(pattern)){
    html+=esc(source.slice(last,match.index));
    const token=match[0];
    const kind=token.startsWith("'")?"sql-string":token.startsWith('"')?"sql-identifier":/^\d/.test(token)?"sql-number":"sql-keyword";
    html+='<span class="'+kind+'">'+esc(token)+'</span>';
    last=match.index+token.length;
  }
  html+=esc(source.slice(last));
  $("sqlHighlightCode").innerHTML=html||" ";
  $("sqlHighlight").scrollTop=$("sqlInput").scrollTop;
  $("sqlHighlight").scrollLeft=$("sqlInput").scrollLeft;
}
function historyKey(){return "cosmic_sql_history_"+(state.project?.id||"none");}
function readHistory(){try{return JSON.parse(localStorage.getItem(historyKey())||"[]");}catch{return [];}}
function saveHistory(query,success){try{const items=readHistory().filter(x=>x.query!==query);items.unshift({query,success,at:new Date().toISOString()});localStorage.setItem(historyKey(),JSON.stringify(items.slice(0,20)));}catch{}renderHistory();}
function renderHistory(){
  const items=readHistory(),el=$("historyList");if(!el)return;
  if(!items.length){el.innerHTML='<span class="muted">No recent queries.</span>';return;}
  el.innerHTML=items.map((item,i)=>'<button class="history-item" data-index="'+i+'"><span class="history-dot '+(item.success?"ok":"bad")+'"></span><code></code><small></small></button>').join("");
  el.querySelectorAll(".history-item").forEach((button,i)=>{button.querySelector("code").textContent=items[i].query.replace(/\s+/g," ").slice(0,120);button.querySelector("small").textContent=new Date(items[i].at).toLocaleString("id-ID");button.onclick=()=>{$("sqlInput").value=items[i].query;highlightSQL();};});
}
$("clearHistory").onclick=()=>{try{localStorage.removeItem(historyKey());}catch{}renderHistory();};
function renderSQLResult(data){
  $("sqlHead").innerHTML="<tr>"+data.columns.map(c=>"<th>"+esc(c)+"</th>").join("")+"</tr>";
  if(!data.rows?.length){$("sqlBody").innerHTML='<tr><td class="muted" colspan="'+Math.max(1,data.columns.length)+'">'+esc(data.message||"Statement completed. No rows returned.")+'</td></tr>';}
  else {$("sqlBody").innerHTML=data.rows.map(row=>"<tr>"+row.map(value=>"<td><span></span></td>").join("")+"</tr>").join("");$("sqlBody").querySelectorAll("tr").forEach((tr,i)=>tr.querySelectorAll("td span").forEach((span,j)=>span.textContent=data.rows[i][j]===null?"NULL":typeof data.rows[i][j]==="object"?JSON.stringify(data.rows[i][j]):String(data.rows[i][j])));}
  $("sqlResultMeta").textContent=data.row_count+" rows returned"+(data.affected_rows!==null?", "+data.affected_rows+" rows affected":"")+(data.truncated?" · output capped at 500 rows":"");
  $("sqlStatus").textContent="SUCCESS";$("sqlStatus").classList.add("success");
}
async function runSQL(){
  if(!state.project)return;
  const query=$("sqlInput").value.trim();if(!query)return;
  const button=$("runSQL");setBusy(button,true,"Running…");$("sqlMessage").textContent="Executing query…";$("sqlMessage").classList.remove("error");$("sqlStatus").textContent="RUNNING";$("sqlStatus").classList.remove("success");
  try{
    const data=await $api("/api/projects/"+state.project.id+"/sql/query",{method:"POST",body:JSON.stringify({query})});
    renderSQLResult(data);$("sqlMessage").textContent="Query executed successfully · "+(data.schema||"project schema");saveHistory(query,true);
    if(/^(create|alter|drop|truncate)\b/i.test(query)){await loadTables();}
  }catch(err){
    $("sqlStatus").textContent="ERROR";$("sqlMessage").textContent=err.message;$("sqlMessage").classList.add("error");$("sqlBody").innerHTML='<tr><td class="error-text">'+esc(err.message)+'</td></tr>';saveHistory(query,false);
  }finally{setBusy(button,false);}
}
$("runSQL").onclick=runSQL;
$("sqlInput").addEventListener("keydown",e=>{if((e.ctrlKey||e.metaKey)&&e.key==="Enter"){e.preventDefault();runSQL();}});
$("sqlInput").addEventListener("input",()=>{$("sqlMessage").classList.remove("error");highlightSQL();});
$("sqlInput").addEventListener("scroll",()=>{ $("sqlHighlight").scrollTop=$("sqlInput").scrollTop; $("sqlHighlight").scrollLeft=$("sqlInput").scrollLeft; });

async function checkBackend(){
  const stateEl=$("connectionState"),url=API_BASE_URL;$("backendUrlLabel").textContent=url;stateEl.textContent="● Checking";
  try{const res=await fetch(url+"/health");if(!res.ok)throw new Error();const data=await res.json();stateEl.textContent="● Online";$("backendUrlLabel").textContent=url+" · "+(data.database||data.status||"healthy");}
  catch{stateEl.textContent="● Offline";}
}
async function restoreSession(){
  try{
    const response=await fetch("/api/proxy?path="+encodeURIComponent("/api/auth/refresh"),{method:"POST",headers:{"Content-Type":"application/json"}});
    if(!response.ok)return false;
    const data=await response.json();accessToken=data.access_token;updateAccount(data.user);return true;
  }catch{return false;}
}
function updateAccount(user){
  const account=document.querySelector(".account");if(!account)return;
  account.querySelector(".avatar").textContent=(user.display_name||user.email||"U").charAt(0).toUpperCase();
  const label=account.querySelector("span:nth-child(2)");label.textContent=user.display_name||user.email;
  const detail=document.createElement("small");detail.textContent=user.email;label.appendChild(detail);
}
function showAuthGate(){
  $("authGate").hidden=false;document.querySelector("main").hidden=true;document.querySelector(".sidebar").hidden=true;
}
function showApp(){
  $("authGate").hidden=true;document.querySelector("main").hidden=false;document.querySelector(".sidebar").hidden=false;
}
function setAuthMode(mode){
  authMode=mode;
  $("authTitle").textContent=mode==="register"?"Create your account":"Welcome back";
  $("authSubtitle").textContent=mode==="register"?"Start building with your own backend workspace.":"Sign in to manage your projects and database.";
  $("authNameField").hidden=mode!=="register";$("authName").required=mode==="register";
  $("authPassword").autocomplete=mode==="register"?"new-password":"current-password";
  $("authPassword").minLength=mode==="register"?10:1;
  $("authSubmit").textContent=mode==="register"?"Create account":"Sign in";
  $("authSwitchText").textContent=mode==="register"?"Already have an account?":"New to Cosmic Backend?";
  $("authSwitch").textContent=mode==="register"?"Sign in":"Create account";$("authError").textContent="";
}
$("authSwitch").onclick=()=>setAuthMode(authMode==="login"?"register":"login");
$("profileButton").onclick=async()=>{const name=prompt("Display name:",document.querySelector(".account span:nth-child(2)")?.childNodes[0]?.textContent?.trim()||"");if(name===null)return;try{const user=await $api("/api/auth/me",{method:"PATCH",body:JSON.stringify({display_name:name})});updateAccount(user);}catch(err){alert(err.message);}};
$("logoutButton").onclick=async()=>{try{await $api("/api/auth/logout",{method:"POST"});}catch{}accessToken=null;showAuthGate();setAuthMode("login");};
$("authForm").onsubmit=async e=>{
  e.preventDefault();const button=$("authSubmit");setBusy(button,true,"Please wait…");$("authError").textContent="";
  try{
    const path=authMode==="register"?"/api/auth/register":"/api/auth/login";
    const payload={email:$("authEmail").value.trim(),password:$("authPassword").value};
    if(authMode==="register")payload.display_name=$("authName").value.trim();
    const response=await fetch("/api/proxy?path="+encodeURIComponent(path),{method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify(payload)});
    const data=await response.json().catch(()=>({}));if(!response.ok)throw new Error(data.detail||"Authentication failed");
    accessToken=data.access_token;updateAccount(data.user);showApp();await startWorkspace();
  }catch(err){$("authError").textContent=err.message;}
  finally{setBusy(button,false);}
};
async function startWorkspace(){
  await renderProjects();
  const savedId=(()=>{try{return localStorage.getItem("cosmic_backend_active_project")}catch{return null}})();
  if(savedId){const project=state.projects.find(p=>p.id===savedId);if(project){state.project=project;$("workspaceProjectName").textContent=project.name;$("workspaceProjectMeta").textContent=project.region+" · PostgreSQL isolated schema";$("schemaBadge").textContent="project_"+project.id.replaceAll("-","");$("sqlSchemaLabel").textContent=$("schemaBadge").textContent;}}
  const initial=location.hash==="#projects"?"projects":location.hash==="#workspace"&&state.project?"workspace":location.hash==="#platform"&&state.project?"platform":"overview";
  showPage(initial,false);
}
async function init(){
  highlightSQL();await checkBackend();
  if(!await restoreSession()){showAuthGate();return;}
  showApp();await startWorkspace();
}
init();
