(function(){
"use strict";
var leagues={
 mlb:{sport:"baseball",name:"MLB",league:"mlb",columns:[["W","wins"],["L","losses"],["PCT","winPercent"],["GB","gamesBehind"],["RS","pointsFor"],["RA","pointsAgainst"]]},
 nfl:{sport:"football",name:"NFL",league:"nfl",columns:[["W","wins"],["L","losses"],["T","ties"],["PCT","winPercent"],["PF","pointsFor"],["PA","pointsAgainst"]]},
 nba:{sport:"basketball",name:"NBA",league:"nba",columns:[["W","wins"],["L","losses"],["PCT","winPercent"],["GB","gamesBehind"],["PPG","avgPointsFor"],["OPPG","avgPointsAgainst"]]},
 nhl:{sport:"hockey",name:"NHL",league:"nhl",columns:[["GP","gamesPlayed"],["W","wins"],["L","losses"],["OTL","otLosses"],["PTS","points"],["PCT","winPercent"]]}
};
var root=document.getElementById("standings-content"),status=document.getElementById("standings-status"),buttons=document.querySelectorAll("[data-league]");
var cache={};
function esc(s){return String(s==null?"":s).replace(/[&<>"']/g,function(c){return {"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#39;"}[c]})}
function statMap(entry){var out={};(entry.stats||[]).forEach(function(s){out[s.name]=s.displayValue!=null?s.displayValue:(s.value!=null?s.value:"")});return out}
function getGroups(data){
 var groups=[],seen={};
 function walk(node,conference,depth){
  if(!node||typeof node!=="object")return;
  var entries=(node.standings&&node.standings.entries)||[];
  var kept=entries.filter(function(entry){
   var id=entry.team&&entry.team.id;
   if(id&&seen[id])return false;
   if(id)seen[id]=true;
   return true;
  });
  if(kept.length)groups.push({name:node.name||conference||"Standings",entries:kept});
  (node.children||[]).forEach(function(child){
   walk(child,depth===0?(child.name||""):conference,depth+1);
  });
 }
 walk(data,"",0);
 return groups;
}
function sortEntries(key,entries){
 var primary=key==="nhl"?"points":"winPercent";
 var secondary=key==="nhl"?"wins":"wins";
 function raw(entry,name){
  var stat=(entry.stats||[]).find(function(s){return s.name===name});
  return stat&&stat.value!=null?Number(stat.value):0;
 }
 return entries.slice().sort(function(a,b){
  var diff=raw(b,primary)-raw(a,primary);
  if(diff)return diff;
  diff=raw(b,secondary)-raw(a,secondary);
  if(diff)return diff;
  return 0;
 });
}
function render(key,data){
 var cfg=leagues[key],groups=getGroups(data);
 groups=groups.map(function(group){return {name:group.name,entries:sortEntries(key,group.entries)}});
 if(!groups.length){root.innerHTML='<div class="standings-empty">Standings are not available right now. Please check back shortly.</div>';return}
 root.innerHTML=groups.map(function(group){
  var rows=group.entries.map(function(entry){
   var team=entry.team||{},stats=statMap(entry),logo=(team.logos&&team.logos[0]&&team.logos[0].href)||"";
   var cells=cfg.columns.map(function(col){var value=stats[col[1]];return "<td>"+esc(value==null||value===""?"—":value)+"</td>"}).join("");
   return "<tr><td><div class='standings-team'>"+(logo?"<img src='"+esc(logo)+"' alt='' loading='lazy'>":"")+"<span>"+esc(team.displayName||team.name||"Team")+"</span></div></td>"+cells+"</tr>";
  }).join("");
  var heads="<th>Team</th>"+cfg.columns.map(function(c){return "<th>"+esc(c[0])+"</th>"}).join("");
  return "<section class='standings-group'><h2>"+esc(group.name)+"</h2><div class='standings-table-wrap'><table class='standings-table'><thead><tr>"+heads+"</tr></thead><tbody>"+rows+"</tbody></table></div></section>";
 }).join("");
}
function load(key){
 buttons.forEach(function(b){b.classList.toggle("on",b.dataset.league===key)});
 status.textContent="Loading "+leagues[key].name+" standings…";
 if(cache[key]){render(key,cache[key]);status.textContent=leagues[key].name+" standings · Updated "+new Date().toLocaleTimeString([], {hour:"numeric",minute:"2-digit"});return}
 var cfg=leagues[key],url="https://site.api.espn.com/apis/v2/sports/"+cfg.sport+"/"+cfg.league+"/standings?level=3";
 fetch(url).then(function(r){if(!r.ok)throw new Error("Request failed");return r.json()}).then(function(data){cache[key]=data;render(key,data);status.textContent=cfg.name+" standings · Updated "+new Date().toLocaleTimeString([], {hour:"numeric",minute:"2-digit"})}).catch(function(){root.innerHTML='<div class="standings-empty">We could not load the standings right now. Please refresh the page in a moment.</div>';status.textContent="Standings temporarily unavailable."});
}
buttons.forEach(function(b){b.addEventListener("click",function(){load(b.dataset.league)})});
load("mlb");
})();
