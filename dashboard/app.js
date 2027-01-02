/* DATA 由模板注入 */
// 数据生成时的局部失败提示（如消息面共振抓取失败），避免页面静默显示空数据
(function(){
  const ws=(DATA&&DATA.warnings)||[];
  const box=document.getElementById('dataWarn');
  if(box&&ws.length){
    document.getElementById('dataWarnTxt').textContent='数据提示：'+ws.join('；');
    box.style.display='flex';
  }
})();
/* BUILD_ID 由模板注入 */

// ===== 版本徽章 & 旧缓存自检 =====
// 页面是静态内联数据，一旦被浏览器/SW 缓存旧版，整页数据都会滞后。
// 这里定期向云端 version.json 比对构建版本，发现旧缓存立即醒目提示并可一键清缓存刷新。
(function(){
  const badge=document.getElementById('verBadge');
  const alertBox=document.getElementById('verAlert');
  const alertTxt=document.getElementById('verAlertTxt');
  const reloadBtn=document.getElementById('verReloadBtn');
  const sc=new URLSearchParams(location.search).get('sharecode');
  const AUTO_KEY='astock_ver_autoreload';
  const AUTO_COOLDOWN=40000; // 自动重载冷却40秒，防止云端/本地始终不一致时死循环
  function setBadge(txt,cls){badge.textContent=txt;badge.className='ver-badge '+cls;}

  // 清缓存 + 注销SW + 带防缓存参数强制重载到最新版
  async function hardReload(){
    try{
      if('caches' in window){const keys=await caches.keys();await Promise.all(keys.map(k=>caches.delete(k)));}
      if('serviceWorker' in navigator){const regs=await navigator.serviceWorker.getRegistrations();await Promise.all(regs.map(r=>r.unregister()));}
    }catch(e){}
    try{ sessionStorage.setItem(AUTO_KEY,String(Date.now())); }catch(e){}
    const u=new URL(location.href);u.searchParams.set('_v',Date.now());
    location.replace(u.toString());
  }

  // 盘中数据新鲜度自检：优先用 epoch 秒（与时区无关），兼容旧版北京时间字符串
  function dataStaleNote(){
    const genTs=Number(DATA.generated_ts);
    const t=(Number.isFinite(genTs)&&genTs>0)
      ? genTs*1000
      : (DATA.generated ? new Date(DATA.generated.replace(' ','T')+'+08:00').getTime() : NaN);
    if(!isFinite(t)) return '';
    const mins=Math.floor((Date.now()-t)/60000);
    if(!isFinite(mins)||mins<0) return '';
    const bj=new Date(Date.now()+8*3600*1000);
    const wd=bj.getUTCDay(), hm=bj.getUTCHours()*60+bj.getUTCMinutes();
    const shouldRefresh = wd>=1 && wd<=5 && hm>=9*60+5 && hm<=15*60+5; // 交易时段约每10–15分钟刷新
    return (shouldRefresh && mins>15) ? `数据滞后 ${mins} 分钟` : '';
  }

  // auto=true：打开页面时自动更新；auto=false：仅提示（页面内定时复核/手动点徽章，不打断操作）
  async function checkVersion(auto){
    try{
      const url='version.json?t='+Date.now()+(sc?'&sharecode='+encodeURIComponent(sc):'');
      const r=await fetch(url,{cache:'no-store'});
      if(!r.ok)return;
      const v=await r.json();
      const cloud=v.build_id||'';
      if(cloud && cloud!==BUILD_ID){
        setBadge('旧缓存 → 自动更新中…','stale');
        alertTxt.innerHTML=`⚠ 检测到旧缓存（本页 ${BUILD_ID}，云端 <b>${cloud}</b>），正在自动刷新到最新版…`;
        alertBox.style.display='flex';
        if(auto){
          let last=0;
          try{ last=Number(sessionStorage.getItem(AUTO_KEY)||0); }catch(e){}
          if(Date.now()-last>AUTO_COOLDOWN){ hardReload(); }
          else{ setBadge('旧缓存 '+BUILD_ID+' → 最新 '+cloud,'stale'); }
        }
      }else{
        const stale=dataStaleNote();
        if(stale){
          setBadge('版本 '+BUILD_ID+' · '+stale,'stale');
          alertTxt.innerHTML=`⚠ 云端数据生成于 <b>${DATA.generated}</b>（已 ${stale}），交易时段约每10–15分钟自动刷新。若持续滞后，可能是后台定时刷新未执行，可稍后重开或点徽章复核。`;
          alertBox.style.display='flex';
        }else{
          setBadge('版本 '+BUILD_ID+' · 最新','ok');
          alertBox.style.display='none';
        }
        try{ sessionStorage.removeItem(AUTO_KEY); }catch(e){}
      }
    }catch(e){ setBadge('版本 '+BUILD_ID,'ok'); }
  }
  badge.addEventListener('click',()=>checkVersion(false));
  reloadBtn.addEventListener('click',hardReload);
  checkVersion(true);                            // 每次打开：自动比对，旧缓存即自动更新
  setInterval(()=>checkVersion(false),5*60*1000); // 页面内每5分钟只提示，不打断看盘
})();

// 外部文本（财联社电报/题材/涨停原因/行情名称）统一 HTML 转义，防止破版与注入
function esc(v){
  return String(v==null?'':v)
    .replace(/&/g,'&amp;').replace(/</g,'&lt;').replace(/>/g,'&gt;')
    .replace(/"/g,'&quot;').replace(/'/g,'&#39;');
}
function fnum(v,d=2){return v==null?'-':Number(v).toLocaleString('zh-CN',{minimumFractionDigits:d,maximumFractionDigits:d})}
function sign(v,d=2){return v==null?'-':(v>0?'+':'')+fnum(v,d)}
function cls(v){return v>0?'up':v<0?'down':''}
function color(v){return v>0?'#ef5c63':v<0?'#27c58a':'#8996a8'}
// 可点击股票名
function slink(code,name){
  return `<span class="stock-link" data-code="${esc(code)}">${esc(name)}</span>`;
}

// ===== 概览 =====
const ov=DATA.overview;
const qdate=DATA.quote_date||'--';
const ldate=DATA.live_date||qdate;
const ltime=(DATA.quote_time||'').slice(11,16);
const klive=DATA.kline_live;
const priceLabel=klive?`实时价 ${ldate} ${ltime}`:`最新收盘 ${qdate}`;
document.getElementById('subtitle').innerHTML=
  `全市场 ${DATA.total} 只 · <b style="color:#27c58a">${priceLabel}</b> · `+
  (klive
    ? `<b style="color:#27c58a">日K含当日实时bar ${ldate}（盘中随价重算）</b>`
    : `<b style="color:#8996a8">日K/形态 ${qdate} 收盘</b>`)+
  `<br>涨跌平 ${ov.up}/${ov.down}/${ov.flat}（平盘含停牌）· ${DATA.tier==='snapshot'?'快照档':'深度档'} · 行情约每5分钟、深度约每10分钟刷新 · 生成于 ${DATA.generated}`;
const stats=[
  {num:ov.up,lbl:'上涨家数',c:'up'},
  {num:ov.down,lbl:'下跌家数',c:'down'},
  {num:ov.limit_up,lbl:'涨停',c:'up'},
  {num:ov.limit_down,lbl:'跌停',c:'down'},
];
document.getElementById('overview').innerHTML=stats.map(s=>
  `<div class="card stat"><div class="num ${s.c}">${s.num}</div><div class="lbl">${s.lbl}</div></div>`).join('');

// ===== 财联社实时头条（消息面入口） =====
(function(){
  const cls=(DATA.resonance||{}).cls||{};
  const hl=cls.headline||{}, flash=cls.flash||{}, bullets=cls.bullets||[];
  const hlBox=document.getElementById('clsHeadline');
  if(hl.title){
    hlBox.innerHTML=`<div class="headline-wrap">
      <h2><span class="hl-tag">${esc(hl.time||'最新')}</span>${esc(hl.title)}</h2></div>`;
  }else{hlBox.innerHTML='<div class="note">暂无头条数据</div>';}
  document.getElementById('clsFlash').innerHTML=flash.text
    ?`<span class="fl-tag">快讯 ${esc(flash.time||'')}</span>${esc(flash.text)}`:'';
  document.getElementById('clsBullets').innerHTML=bullets.map(b=>{
    const r=b.reading||0; const rh=r>=10000?(r/10000).toFixed(1)+'W':(r||'');
    return `<div class="bullet-item"><span class="bt">${esc(b.time||'')}</span>
      <span class="bttl" data-tele-title="${encodeURIComponent(b.title||'')}" data-tele-content="${encodeURIComponent(b.content||'')}">${esc(b.title||'')}</span>
      <span class="br">阅${rh}</span></div>`;
  }).join('');
  const hls=cls.hot_lines||[];
  const officialExt=cls.ext_mode==='official';
  document.getElementById('clsHotlines').innerHTML=hls.length
    ?`<span style="color:var(--muted);font-size:11px">${officialExt?'官方题材热度':'风口主线'}</span>`+hls.map(x=>
      `<span class="hotline-chip" title="${esc(x.desc)}">${esc(x.name)} <b>${esc((x.age||'').replace(' ',''))}</b></span>`).join('')
    :(officialExt?'<div class="note" style="margin-top:8px">扩展栏目中的 VIP研报 需配置镜像站；电报、头条、快讯与题材热度已默认启用。</div>':'');
  // 点击 bullet 打开原文弹窗
  document.getElementById('clsBullets').addEventListener('click',e=>{
    const el=e.target.closest('.bttl'); if(!el)return;
    const title=decodeURIComponent(el.dataset.teleTitle||'');
    const content=decodeURIComponent(el.dataset.teleContent||'')||title;
    if(window.__resShowTele)window.__resShowTele([{title,content,time:el.querySelector?'' :''}],'财联社快讯');
    else{ // 共振弹窗尚未初始化时的兜底
      document.getElementById('teleBody').innerHTML=`<div class="tele-item"><div class="tele-title">${esc(title)}</div><div class="tele-content">${esc(content)}</div></div>`;
      document.getElementById('teleTitle').textContent='财联社快讯';
      document.getElementById('teleMask').classList.add('show');
    }
  });
})();

// ===== 板块热力图 =====
const heat=DATA.heat;
const hc=echarts.init(document.getElementById('heatChart'),'dark');
hc.setOption({
  backgroundColor:'transparent',
  grid:{left:70,right:20,top:10,bottom:20},
  xAxis:{type:'value',axisLabel:{color:'#8996a8'},splitLine:{lineStyle:{color:'#243041'}}},
  yAxis:{type:'category',data:heat.map(h=>h.board),axisLabel:{color:'#edf2f7'}},
  series:[{type:'bar',data:heat.map(h=>({value:h.avg_pct,itemStyle:{color:color(h.avg_pct)}})),
    label:{show:true,position:'right',formatter:p=>sign(p.value)+'%',color:'#edf2f7'}}]
});
document.getElementById('heatDetail').innerHTML=heat.map(h=>
  `<div class="heat-row">
     <span class="heat-name">${h.board}</span>
     <div class="heat-bar" style="width:${Math.min(100,h.up_ratio)}%;background:${h.up_ratio>50?'#ef5c63':'#27c58a'};opacity:.7"></div>
     <span class="heat-val ${cls(h.avg_pct)}">${sign(h.avg_pct)}%</span>
     <span style="color:#8996a8;font-size:11px">涨${h.up_ratio}% · 额${fnum(h.amount,0)}亿</span>
   </div>`).join('');

// ===== 涨停连板（增强：行业/概念/涨停原因/带动性） =====
const lu=DATA.limitup;
document.getElementById('luKpi').innerHTML=
  `<span>涨停 <b class="up">${lu.count}</b></span>
   <span>跌停 <b class="down">${lu.down_count}</b></span>
   <span>炸板 <b>${lu.near_count}</b></span>
   <span>封板率 <b>${lu.seal_ratio}%</b></span>
   <span>最高 <b>${lu.max_streak||'-'}连板</b></span>`;
// 大盘情绪卡
const moodCls=lu.mood_cls||'neutral';
document.getElementById('luMood').innerHTML=
  `<span class="mood-badge mood-${moodCls}">市场情绪：${lu.mood||'中性'}</span>
   <div style="color:var(--muted);font-size:11px;margin-top:6px">${lu.source||''} · 数据截止 ${DATA.quote_date}</div>`;

function roleBadge(r){
  if(r==='龙头')return '<span class="badge lead">龙头</span>';
  if(r==='中军')return '<span class="badge mid">中军</span>';
  return '<span class="badge follow">跟风</span>';
}
function conceptTags(arr){
  return (arr||[]).slice(0,4).map(c=>`<span class="concept-tag">${esc(c)}</span>`).join('');
}
let curLu='detail';
function renderLu(){
  let h='';
  if(curLu==='detail'){
    h=`<table><thead><tr><th>#</th><th>名称</th><th>行业</th><th>连板</th><th>角色</th><th>封板</th><th>封单(亿)</th><th>炸板</th><th>涨停原因/概念</th></tr></thead><tbody>`;
    (lu.leaders||[]).forEach((x,i)=>{
      const sb=x.streak>=2?`<span class="badge fire">${x.streak}连板</span>`:'首板';
      h+=`<tr><td>${i+1}</td><td>${slink(x.code,x.name)}<br><span style="color:var(--muted);font-size:10px">${esc(x.code)}</span></td>
        <td>${esc(x.industry)}</td><td>${sb}</td><td>${roleBadge(x.role)}</td>
        <td>${esc(x.seal_time)}</td><td>${fnum(x.fund)}</td><td>${esc(x.bomb)}</td>
        <td class="reason-cell" title="${esc(x.reason)}">${(x.concepts&&x.concepts.length)?conceptTags(x.concepts):esc(x.reason)}</td></tr>`;
    });
    h+='</tbody></table>';
  }else if(curLu==='concept'){
    h=`<div class="note" style="margin:0 0 8px">相同概念有 2 只以上涨停即为"共振题材"，涨停家数越多、连板越高，题材越可能是当日主线。</div>`;
    h+=`<table><thead><tr><th>#</th><th>概念题材</th><th>涨停数</th><th>最高连板</th><th>龙头</th><th>跟风个股</th></tr></thead><tbody>`;
    (lu.concept_board||[]).forEach((x,i)=>{
      h+=`<tr><td>${i+1}</td><td class="name-cell"><span class="concept-tag">${esc(x.concept)}</span></td>
        <td><b class="up">${x.count}</b></td><td>${x.max_streak}板</td>
        <td>${esc(x.leader)}</td><td class="reason-cell">${esc(x.stocks.join('、'))}</td></tr>`;
    });
    h+='</tbody></table>';
  }else if(curLu==='industry'){
    h=`<div class="note" style="margin:0 0 8px">按行业统计涨停家数，反映资金在哪些行业集中发力。</div>`;
    h+=`<table><thead><tr><th>#</th><th>行业板块</th><th>涨停数</th><th>最高连板</th><th>板块龙头</th><th>涨停个股</th></tr></thead><tbody>`;
    (lu.industry_board||[]).forEach((x,i)=>{
      h+=`<tr><td>${i+1}</td><td class="name-cell">${esc(x.industry)}</td>
        <td><b class="up">${x.count}</b></td><td>${x.max_streak}板</td>
        <td>${esc(x.leader)}</td><td class="reason-cell">${esc(x.stocks.join('、'))}</td></tr>`;
    });
    h+='</tbody></table>';
  }else if(curLu==='leader'){
    h=`<div class="note" style="margin:0 0 8px">带动性综合连板高度、封板时间、封单额、炸板情况评分：龙头 &gt; 中军 &gt; 跟风。龙头涨停对板块/概念有示范和带动作用。</div>`;
    h+=`<table><thead><tr><th>#</th><th>名称</th><th>行业</th><th>连板</th><th>角色</th><th>得分</th><th>封板</th><th>封单(亿)</th></tr></thead><tbody>`;
    (lu.top_leaders||[]).forEach((x,i)=>{
      const sb=x.streak>=2?`${x.streak}连板`:'首板';
      h+=`<tr><td>${i+1}</td><td>${slink(x.code,x.name)}<br><span style="color:var(--muted);font-size:10px">${esc(x.code)}</span></td>
        <td>${esc(x.industry)}</td><td>${sb}</td><td>${roleBadge(x.role)}</td>
        <td><b>${x.score}</b></td><td>${esc(x.seal_time)}</td><td>${fnum(x.fund)}</td></tr>`;
    });
    h+='</tbody></table>';
  }
  document.getElementById('limitup').innerHTML=h||'<div class="note">无数据</div>';
}
renderLu();
const luTabs=document.getElementById('luTabs');
luTabs.querySelectorAll('.tab').forEach(t=>t.onclick=()=>{
  luTabs.querySelectorAll('.tab').forEach(x=>x.classList.remove('active'));
  t.classList.add('active'); curLu=t.dataset.k; renderLu();
});
const dist=Object.entries(lu.streak_dist||{}).map(([k,v])=>`${k=='1'?'首板':k+'连板'} ${v}只`).join(' · ');
const bdist=Object.entries(lu.board_dist||{}).map(([k,v])=>`${k} ${v}只`).join(' · ');
const dlist=(lu.down_list||[]).map(x=>`${x.name}(${x.code})`).join('、');
document.getElementById('luExtra').innerHTML=
  `连板高度：${dist}<br>涨停板块：${bdist}${dlist?'<br>跌停股：'+dlist:''}<br>
   概念/行业来自东财涨停池与同花顺涨停原因；带动性为量价规则推断，非实时封单数据，仅供参考。`;

// ===== 涨幅榜 tabs =====
const lb=DATA.leaderboards;
const lbKeys=Object.keys(lb);
let curLb=lbKeys[0];
const tabsEl=document.getElementById('lbTabs');
tabsEl.innerHTML=lbKeys.map((k,i)=>`<div class="tab ${i===0?'active':''}" data-k="${k}">${k}</div>`).join('');
tabsEl.querySelectorAll('.tab').forEach(t=>t.onclick=()=>{
  tabsEl.querySelectorAll('.tab').forEach(x=>x.classList.remove('active'));
  t.classList.add('active'); curLb=t.dataset.k; renderLb();
});
const PREVIEW_N=20; // 默认预览条数，点"展开全部"看完整榜单
function boardRows(title,arr,cols,rowFn,uid){
  if(!arr||!arr.length)return '';
  let h=`<div style="margin:10px 0 4px;color:#8996a8;font-size:12px">${title}<span class="row-count">共 ${arr.length} 只</span></div>`;
  h+=`<table><thead><tr>${cols.map(c=>`<th>${c}</th>`).join('')}</tr></thead><tbody>`;
  arr.forEach((s,i)=>{
    const hide=i>=PREVIEW_N?' style="display:none"':'';
    h+=`<tr${hide}>${rowFn(s,i)}</tr>`;
  });
  h+='</tbody></table>';
  if(arr.length>PREVIEW_N){
    h+=`<div class="expand-btn" data-uid="${uid||''}" onclick="expandRows(this)">展开全部 ${arr.length} 只 ▼</div>`;
  }
  return h;
}
function expandRows(el){
  const tbl=el.previousElementSibling;
  tbl.querySelectorAll('tr[style*="display:none"]').forEach(tr=>tr.style.display='');
  el.remove();
}
function renderBoard(title,arr){
  const cols=['#','名称','代码','板块','现价','涨幅','5日%','10日%','20日%','额(亿)'];
  const rowFn=(s,i)=>`<td>${i+1}</td><td>${slink(s.code,s.name)}${stFlag(s)}</td><td>${s.code}</td><td>${s.board}</td>
      <td>${fnum(s.price)}</td><td class="${cls(s.pct)}">${sign(s.pct)}%</td>
      <td class="${cls(s.pct5)}">${sign(s.pct5)}</td><td class="${cls(s.pct10)}">${sign(s.pct10)}</td><td class="${cls(s.pct20)}">${sign(s.pct20)}</td><td>${fnum(s.amount)}</td>`;
  return boardRows(title,arr,cols,rowFn,'lb');
}
function renderLb(){
  const g=lb[curLb];
  let h=renderBoard('全部',g.all);
  ['沪深主板','科创板','创业板'].forEach(b=>{h+=renderBoard(b,g[b])});
  document.getElementById('leaderboard').innerHTML=h||'暂无数据';
}
renderLb();

// ===== 成交量榜 tabs =====
const vb=DATA.volume_boards;
const vbKeys=Object.keys(vb);
let curVb=vbKeys[0];
const vTabs=document.getElementById('volTabs');
vTabs.innerHTML=vbKeys.map((k,i)=>`<div class="tab ${i===0?'active':''}" data-k="${k}">${k}累计</div>`).join('');
vTabs.querySelectorAll('.tab').forEach(t=>t.onclick=()=>{
  vTabs.querySelectorAll('.tab').forEach(x=>x.classList.remove('active'));
  t.classList.add('active'); curVb=t.dataset.k; renderVb();
});
function renderVb(){
  const arr=vb[curVb];
  const cols=['#','名称','代码','板块','成交量(万手)','现价','涨幅','额(亿)'];
  const rowFn=(s,i)=>`<td>${i+1}</td><td>${slink(s.code,s.name)}${stFlag(s)}</td><td>${s.code}</td><td>${s.board}</td>
      <td>${fnum(s.vol,0)}</td><td>${fnum(s.price)}</td>
      <td class="${cls(s.pct)}">${sign(s.pct)}%</td><td>${fnum(s.amount)}</td>`;
  document.getElementById('volboard').innerHTML=boardRows('',arr,cols,rowFn,'vb');
}
renderVb();

// ===== 新高 =====
const nh=DATA.newhigh;
const nhCols=['#','名称','代码','板块','现价','涨幅','类型','量比','主力意图'];
const nhRowFn=(s,i)=>`<td>${i+1}</td><td>${slink(s.code,s.name)}</td><td>${s.code}</td><td>${s.board}</td>
    <td>${fnum(s.price)}</td><td class="${cls(s.pct)}">${sign(s.pct)}%</td>
    <td>${s.strength}</td><td>${fnum(s.vol_ratio)}</td><td style="text-align:left">${s.intent}</td>`;
document.getElementById('newhigh').innerHTML=boardRows('',nh,nhCols,nhRowFn,'nh');

// ===== 形态选股器 =====
const PR=DATA.pattern_results||{};
const patKeys=Object.keys(PR);
let curPat=patKeys[0];
const patTabs=document.getElementById('patTabs');
patTabs.innerHTML=patKeys.map((k,i)=>{
  const c=PR[k].count;
  return `<div class="tab ${i===0?'active':''}" data-k="${k}">${PR[k].label} (${c})</div>`;
}).join('');
function sigBadge(s){
  if(s==='new')return ' <span class="badge new">新</span>';
  if(s==='del')return ' <span class="badge del">删</span>';
  return '';
}
function stFlag(s){
  return s.st_anomaly?' <span title="名称含ST但涨幅超ST上限，数据源名称与涨跌幅口径不同步（或已摘帽未更名），此处如实展示行情源涨跌幅" style="color:#ffd479;font-size:10px;cursor:help">⚠ST口径</span>':'';
}
function patTable(arr){
  if(!arr.length)return '<div class="note">当前无符合该形态的股票。</div>';
  let h=`<table><thead><tr><th>#</th><th>名称</th><th>代码</th><th>板块</th><th>现价</th><th>涨幅</th><th>5日%</th><th>换手</th><th>额(亿)</th><th>形态依据</th></tr></thead><tbody>`;
  arr.forEach((s,i)=>{
    const desc=Object.values(s.pat_desc||{}).join('；');
    const rowCls=s.sig==='del'?' class="row-del"':'';
    h+=`<tr${rowCls}><td>${i+1}</td><td>${slink(s.code,s.name)}${sigBadge(s.sig)}</td><td>${s.code}</td><td>${s.board}</td>
      <td>${fnum(s.price)}</td><td class="${cls(s.pct)}">${sign(s.pct)}%</td>
      <td class="${cls(s.pct5)}">${sign(s.pct5)}</td><td>${fnum(s.turnover,1)}</td>
      <td>${fnum(s.amount)}</td><td style="text-align:left;font-size:11px;color:#8996a8">${desc}</td></tr>`;
  });
  return h+'</tbody></table>';
}
function renderPat(){
  const g=PR[curPat];
  const pdate=DATA.pattern_date||DATA.kline_date||DATA.quote_date||'--';
  const plive=DATA.pattern_live
    ? `<b style="color:#27c58a">盘中实时 ${pdate}（盘中随价重算）</b>`
    : `<b style="color:#8996a8">收盘 ${pdate}</b>`;
  const parts=[`共 <b>${g.count}</b> 只符合「${g.label}」形态`, `形态口径 ${plive}`];
  if(g.new_count)parts.push(`<span class="badge new">新 ${g.new_count}</span> 当日触发`);
  if(g.del_count)parts.push(`<span class="badge del">删 ${g.del_count}</span> 当日失效`);
  parts.push('新→延续→失效排序，组内按涨幅');
  document.getElementById('patNote').innerHTML=parts.join(' · ')+(g.stocks.length<g.count+g.del_count?`（列出前 ${g.stocks.length} 只）`:'');
  document.getElementById('patResult').innerHTML=patTable(g.stocks);
}
patTabs.querySelectorAll('.tab').forEach(t=>t.onclick=()=>{
  patTabs.querySelectorAll('.tab').forEach(x=>x.classList.remove('active'));
  t.classList.add('active'); curPat=t.dataset.k; renderPat();
});
if(patKeys.length)renderPat();

// ===== 多共振选股 =====
const MR=DATA.multi_resonance||[];
(function(){
  const note=document.getElementById('mrNote');
  const box=document.getElementById('mrResult');
  if(!MR.length){note.textContent='今日无同时符合多个形态的股票。';return;}
  const maxN=MR[0].n;
  const pdate=DATA.pattern_date||DATA.kline_date||DATA.quote_date||'--';
  const plive=DATA.pattern_live?`<b style="color:#27c58a">盘中实时 ${pdate}</b>`:`<b style="color:#8996a8">收盘 ${pdate}</b>`;
  note.innerHTML=`共 <b>${MR.length}</b> 只股票今日共振（最高同时符合 ${maxN} 个形态），按共振数、涨幅排序。形态口径 ${plive}`;
  const pm={n_shape:'N字反包',n_shape_low:'低位放量N字反包',laoyatou:'老鸭头',fenqi:'分歧转强',turtle:'海龟突破',ma_volume:'均线放量',flag:'高窄旗形',limitup_pullback:'涨停回踩',rps:'动量新高'};
  let h=`<table><thead><tr><th>#</th><th>名称</th><th>代码</th><th>板块</th><th>现价</th><th>涨幅</th><th>共振数</th><th>符合形态</th></tr></thead><tbody>`;
  MR.forEach((s,i)=>{
    const tags=(s.pats||[]).map(k=>`<span class="badge fire" style="margin-right:2px">${pm[k]||k}</span>`).join('');
    h+=`<tr><td>${i+1}</td><td>${slink(s.code,s.name)}${sigBadge(s.sig)}</td><td>${s.code}</td><td>${s.board}</td>
      <td>${fnum(s.price)}</td><td class="${cls(s.pct)}">${sign(s.pct)}%</td>
      <td><b style="color:#ffd479">${s.n}</b></td><td style="text-align:left">${tags}</td></tr>`;
  });
  box.innerHTML=h+'</tbody></table>';
})();

// ===== 消息 × 盘面共振 =====
const RES=DATA.resonance||{};
(function(){
  const note=document.getElementById('resNote');
  const tabs=document.getElementById('resTabs');
  const box=document.getElementById('resResult');
  const sum=RES.summary||{};
  const vipOn=(RES.cls||{}).vip_enabled===true || (sum.research||0)>0;
  const defs=[
    ...(vipOn?[{k:'research',label:'研报印证',n:sum.research||0,color:'#b68cff'}]:[]),
    {k:'mainline',label:'共振主线',n:sum.mainline||0,color:'#ef5c63'},
    {k:'pending',label:'消息待验证',n:sum.pending||0,color:'#ffd479'},
    {k:'divergence',label:'盘面背离',n:sum.divergence||0,color:'#72a5ff'},
    {k:'risk',label:'风险提醒',n:sum.risk||0,color:'#bc8cff'},
  ];
  note.innerHTML=`财联社电报更新 ${RES.news_updated||'-'} · 共 ${RES.news_count||0} 条 · 盘面截止 ${RES.quote_date||'-'} 收盘　`+
    defs.map(d=>`<span style="margin-right:12px">${d.label} <b style="color:${d.color}">${d.n}</b></span>`).join('')+
    (RES.live_note?`<div style="margin-top:6px;color:var(--muted);font-size:11px">${esc(RES.live_note)}；待验证已排除实时普涨的题材。</div>`:'')+
    (!vipOn?`<div style="margin-top:6px;color:var(--muted);font-size:11px">VIP研报维度需配置镜像站后启用，当前按电报与盘面判断。</div>`:'');
  let cur='mainline'; // 默认展示「共振主线」，与下方 active 对齐
  tabs.innerHTML=defs.map(d=>`<div class="tab${d.k===cur?' active':''}" data-k="${d.k}">${d.label} <span class="row-count">${d.n}</span></div>`).join('');
  function leaderCell(row){
    const l=row.leader;
    if(!l||!l.name)return '<span style="color:#8996a8">—</span>';
    return slink(l.code||'',l.name)+(l.label?` <span class="badge lead">${esc(l.label)}</span>`:(l.streak?` <span class="badge warn">${l.streak}板</span>`:''));
  }
  function newsCell(row){
    const n=row.news||[];
    if(!n.length)return '<span style="color:#8996a8">—</span>';
    const it=n[0];
    return `<span class="res-theme" data-tele="${encodeURIComponent(row.theme)}" data-idx="0">${esc((it.title||'').slice(0,32))}</span>`;
  }
  function render(){
    const arr=RES[cur]||[];
    if(!arr.length){box.innerHTML=`<div class="note">当前分类暂无结果（基于最新快照与规则判断，随数据刷新变化）。</div>`;return;}
    let tbl='', mob='';
    const heatTxt=n=>{n=n||0;return n>=1e8?(n/1e8).toFixed(1)+'亿':n>=1e4?(n/1e4).toFixed(1)+'W':String(n)};
    if(cur==='research'){
      // 三维印证：研报 + 电报 + 盘面
      tbl=`<table><thead><tr><th>#</th><th>题材</th><th>印证维度</th><th>研报</th><th>消息/热度</th><th>涨停</th><th>龙头</th><th>操作</th></tr></thead><tbody>`;
      arr.forEach((row,i)=>{
        const dims=(row.dims||[]).map(d=>`<span class="badge ${d==='研报'?'mid':d==='电报'?'fire':'lead'}" style="margin-right:2px">${d}</span>`).join('');
        tbl+=`<tr><td>${i+1}</td>
          <td><span class="res-theme" data-tele="${encodeURIComponent(row.theme)}">${esc(row.theme)}</span></td>
          <td style="text-align:left">${dims}</td>
          <td class="res-num"><b style="color:#b68cff">${row.vip_count||0}</b></td>
          <td class="res-num">${row.news_count} <span style="color:var(--muted);font-size:10px">阅${heatTxt(row.news_heat)}</span></td>
          <td class="res-num">${row.limitup_count}</td>
          <td>${leaderCell(row)}</td>
          <td><span class="res-theme" data-tele="${encodeURIComponent('__vip__'+row.theme)}">研报</span> · <span class="res-theme" data-tele="${encodeURIComponent(row.theme)}">电报</span></td></tr>`;
        mob+=`<div class="res-mobile" style="border:1px solid var(--border);border-radius:8px;padding:10px;margin-bottom:8px">
          <div style="display:flex;justify-content:space-between;align-items:center">
            <span class="res-theme" style="font-size:14px" data-tele="${encodeURIComponent(row.theme)}">${i+1}. ${esc(row.theme)}</span>
            <span style="font-size:11px">${dims}</span></div>
          <div style="display:flex;gap:14px;margin-top:8px;font-size:12px;color:var(--muted)">
            <span>研报 <b style="color:#b68cff">${row.vip_count||0}</b></span>
            <span>消息 <b style="color:var(--text)">${row.news_count}</b></span>
            <span>热度 <b style="color:var(--text)">阅${heatTxt(row.news_heat)}</b></span>
            <span>涨停 <b style="color:#ef5c63">${row.limitup_count}</b></span></div>
          <div style="margin-top:8px;font-size:12px">龙头 ${leaderCell(row)}</div>
          <div style="margin-top:8px"><span class="res-theme" data-tele="${encodeURIComponent('__vip__'+row.theme)}">研报观点 ›</span> · <span class="res-theme" data-tele="${encodeURIComponent(row.theme)}">相关电报 ›</span></div>
        </div>`;
      });
      tbl+='</tbody></table>';
    }else if(cur==='risk'){
      tbl=`<table><thead><tr><th>#</th><th>股票</th><th>来源</th><th>偏空度</th><th>时间</th><th>电报标题</th><th>操作</th></tr></thead><tbody>`;
      arr.forEach((r,i)=>{
        const pc=r.pool==='自选股'?'pool-watch':r.pool==='关注池'?'pool-focus':'pool-market';
        tbl+=`<tr><td>${i+1}</td><td>${slink(r.code,r.name)}</td><td><span class="pool-badge ${pc}">${esc(r.pool)}</span></td>
          <td><b style="color:#ff9b95">${esc(r.signal)}</b></td><td>${esc(r.time||'')}</td>
          <td style="text-align:left;font-size:12px">${esc((r.title||'').slice(0,40))}</td>
          <td><span class="res-theme" data-tele="${encodeURIComponent('__risk__'+r.code)}" data-id="r${esc(r.id||'')}">原文</span></td></tr>`;
        mob+=`<div class="res-mobile" style="border:1px solid var(--border);border-radius:8px;padding:10px;margin-bottom:8px">
          <div style="display:flex;justify-content:space-between;align-items:center">
            <div style="font-weight:600">${slink(r.code,r.name)} <span class="pool-badge ${pc}">${esc(r.pool)}</span></div>
            <span style="color:#ff9b95;font-size:12px">偏空 ${esc(r.signal)}</span></div>
          <div style="color:var(--muted);font-size:12px;margin-top:6px">${esc(r.time||'')} ${esc((r.title||'').slice(0,46))}</div>
          <div style="margin-top:6px"><span class="res-theme" data-tele="${encodeURIComponent('__risk__'+r.code)}" data-id="r${r.id||''}">查看原文 ›</span></div>
        </div>`;
      });
      tbl+='</tbody></table>';
    }else{
      const barmax=Math.max(1,...arr.map(x=>x.news_count||0));
      tbl=`<table><thead><tr><th>#</th><th>题材</th><th>消息数</th><th>涨停数</th><th>板块强</th><th>最高连板</th><th>龙头</th><th>最新电报</th><th>操作</th></tr></thead><tbody>`;
      arr.forEach((row,i)=>{
        tbl+=`<tr><td>${i+1}</td>
          <td><span class="res-theme" data-tele="${encodeURIComponent(row.theme)}">${esc(row.theme)}</span></td>
          <td class="res-num"><b>${row.news_count}</b> <span class="res-bar" style="width:${(row.news_count||0)/barmax*30}px"></span></td>
          <td class="res-num">${row.limitup_count}</td>
          <td class="res-num">${row.board_strength}</td>
          <td class="res-num">${row.max_streak||'-'}</td>
          <td>${leaderCell(row)}</td>
          <td style="text-align:left;font-size:12px">${newsCell(row)}</td>
          <td><span class="res-theme" data-tele="${encodeURIComponent(row.theme)}">看原文</span></td></tr>`;
        const it=(row.news||[])[0];
        mob+=`<div class="res-mobile" style="border:1px solid var(--border);border-radius:8px;padding:10px;margin-bottom:8px">
          <div style="display:flex;justify-content:space-between;align-items:center">
            <span class="res-theme" style="font-size:14px" data-tele="${encodeURIComponent(row.theme)}">${i+1}. ${esc(row.theme)}</span>
            <span style="color:#8996a8;font-size:11px">${cur==='pending'?'待验证':cur==='divergence'?'背离':'主线'}</span></div>
          <div style="display:flex;gap:14px;margin-top:8px;font-size:12px;color:var(--muted)">
            <span>消息 <b style="color:var(--text)">${row.news_count}</b></span>
            <span>涨停 <b style="color:#ef5c63">${row.limitup_count}</b></span>
            <span>板块强 <b style="color:var(--text)">${row.board_strength}</b></span>
            <span>连板 <b style="color:var(--text)">${row.max_streak||'-'}</b></span></div>
          ${cur==='pending'&&row.live?`<div style="margin-top:6px;font-size:11px;color:var(--muted)">实时盘面复核：${row.live.n} 只成分股 · 平均 <b style="color:${row.live.avg_pct>=0?'#ef5c63':'#27c58a'}">${row.live.avg_pct>=0?'+':''}${row.live.avg_pct}%</b> · 上涨 ${Math.round(row.live.up_ratio*100)}%</div>`:''}
          <div style="margin-top:8px;font-size:12px">龙头 ${leaderCell(row)}</div>
          ${it?`<div style="margin-top:6px;color:var(--muted);font-size:12px">最新：${esc((it.title||'').slice(0,40))}</div>`:''}
          <div style="margin-top:8px"><span class="res-theme" data-tele="${encodeURIComponent(row.theme)}">看原文 ›</span></div>
        </div>`;
      });
      tbl+='</tbody></table>';
    }
    box.innerHTML=tbl+mob;
  }
  tabs.querySelectorAll('.tab').forEach(t=>t.onclick=()=>{
    tabs.querySelectorAll('.tab').forEach(x=>x.classList.remove('active'));
    t.classList.add('active'); cur=t.dataset.k; render();
  });
  render();
  // 通用原文弹窗渲染（供共振卡片、实时头条共用）
  window.__resShowTele=function(items,title,source){
    const body=document.getElementById('teleBody');
    document.getElementById('teleTitle').innerHTML=esc(title)+(items&&items.length?` <small>共 ${items.length} 条</small>`:'');
    if(!items||!items.length){body.innerHTML='<div class="note">暂无原文。</div>';}
    else{
      body.innerHTML=items.map(it=>{
        const stocks=(it.stocks||[]).map(s=>slink(s.code,s.name)).join(' ');
        const meta=it.column?`<span class="badge mid">${esc(it.column)}</span> `:(it.reading?`<span style="color:var(--muted);font-size:11px">阅${it.reading>=10000?(it.reading/10000).toFixed(1)+'W':it.reading}</span> `:'');
        return `<div class="tele-item">
          <div><span class="tele-time">${esc(it.time||'')}</span>${meta}<span class="tele-title">${esc(it.title||'')}</span></div>
          <div class="tele-content">${esc(it.content||'')}</div>
          ${stocks?`<div class="tele-stocks">关联：${stocks}</div>`:''}
          ${it.summary_only?`<div class="note" style="margin-top:4px">仅显示摘要，原文请见 <a href="${esc(it.source_url||'https://www.cls.cn/telegraph')}" target="_blank" rel="noopener noreferrer" style="color:var(--accent)">财联社</a></div>`:''}
        </div>`;
      }).join('')+(function(){
        const src=source||(RES.cls||{}).site||RES.cls_site||'';
        return /^https?:\/\//i.test(src)?`<div class="note">来源：<a href="${esc(src)}" target="_blank" rel="noopener noreferrer" style="color:var(--accent)">财联社</a></div>`:'';
      })();
    }
    document.getElementById('teleMask').classList.add('show');
  };
  window.__resOpenTele=function(key){
    // key: 题材名 / __risk__code / __vip__题材
    let items=[],title='电报原文',source='';
    if(key.indexOf('__risk__')===0){
      const code=key.slice(8);
      items=(RES.risk||[]).filter(r=>r.code===code).map(r=>({title:r.title,content:r.content,time:r.time,stocks:[{name:r.name,code:r.code}]}));
      title='风险电报 · '+code;
    }else if(key.indexOf('__vip__')===0){
      const theme=decodeURIComponent(key.slice(7));
      let row=null;
      (RES.research||[]).some(x=>{if(x.theme===theme){row=x;return true;}return false;});
      items=(row&&row.vip)||[];
      title=theme+' · 研报观点';
      source=(RES.cls||{}).vip_site||'';
    }else{
      const theme=decodeURIComponent(key);
      let row=null;
      ['mainline','pending','divergence','research'].some(k=>{const f=(RES[k]||[]).find(x=>x.theme===theme);if(f){row=f;return true;}return false;});
      if(row){items=row.news||[];title=theme+' · 相关电报';}
    }
    window.__resShowTele(items,title,source);
  };
  document.addEventListener('click',e=>{
    const el=e.target.closest('.res-theme[data-tele]');
    if(el){e.preventDefault();window.__resOpenTele(el.dataset.tele);}
  });
  function closeTele(){document.getElementById('teleMask').classList.remove('show');}
  document.getElementById('teleMaskClose').onclick=closeTele;
  document.getElementById('teleMask').addEventListener('click',e=>{if(e.target.id==='teleMask')closeTele();});
  document.addEventListener('keydown',e=>{if(e.key==='Escape')closeTele();});
})();

// ===== 全市场行情表（搜索/排序/翻页）=====
const MKT=DATA.screen||[];
let mktPage=0; const PAGE=20;
let mktSort='pct', mktAsc=false;
const mktHeaders=[
  ['code','代码'],['name','名称'],['board','板块'],['price','现价'],
  ['pct','涨幅'],['pct5','5日%'],['pct10','10日%'],['turnover','换手'],
  ['amount','额(亿)'],['vol_ratio','量比'],['pats','形态']
];
const PAT_FULL={n_shape:'N字反包',n_shape_low:'低位放量N字反包',laoyatou:'老鸭头',fenqi:'分歧转强',turtle:'海龟突破',ma_volume:'均线放量',flag:'高窄旗形',limitup_pullback:'涨停回踩',rps:'动量新高'};
const PAT_SHORT={n_shape:'N',n_shape_low:'低N',laoyatou:'鸭',fenqi:'转强',turtle:'龟',ma_volume:'均量',flag:'旗',limitup_pullback:'回踩',rps:'RPS'};
const PAT_LEGEND=Object.keys(PAT_SHORT).map(k=>`${PAT_SHORT[k]}=${PAT_FULL[k]}`).join(' · ');
function patBadges(arr){
  if(!arr||!arr.length)return '';
  return arr.map(k=>`<span class="badge fire" style="margin-right:2px" title="${PAT_FULL[k]||k}">${PAT_SHORT[k]||k}</span>`).join('');
}
function getMktFiltered(){
  const kw=document.getElementById('mktSearch').value.trim().toLowerCase();
  const bd=document.getElementById('mktBoard').value;
  let arr=MKT.filter(s=>{
    if(kw&&!s.name.toLowerCase().includes(kw)&&!s.code.includes(kw))return false;
    if(bd&&s.board!==bd)return false;
    return true;
  });
  arr.sort((a,b)=>{
    let va=a[mktSort], vb=b[mktSort];
    if(mktSort==='pats'){va=(a.pats||[]).length;vb=(b.pats||[]).length;}
    if(va==null)va=-999; if(vb==null)vb=-999;
    if(typeof va==='string')return mktAsc?va.localeCompare(vb):vb.localeCompare(va);
    return mktAsc?va-vb:vb-va;
  });
  return arr;
}
function renderMkt(){
  const arr=getMktFiltered();
  const pages=Math.max(1,Math.ceil(arr.length/PAGE));
  if(mktPage>=pages)mktPage=pages-1;
  const slice=arr.slice(mktPage*PAGE,(mktPage+1)*PAGE);
  let h=`<table><thead><tr>`;
  mktHeaders.forEach(([k,label])=>{
    const arrow=mktSort===k?(mktAsc?'▲':'▼'):'';
    h+=`<th data-k="${k}" style="cursor:pointer">${label} ${arrow}</th>`;
  });
  h+=`</tr></thead><tbody>`;
  slice.forEach(s=>{
    h+=`<tr><td>${s.code}</td><td>${slink(s.code,s.name)}${stFlag(s)}</td><td>${s.board}</td>
      <td>${fnum(s.price)}</td><td class="${cls(s.pct)}">${sign(s.pct)}%</td>
      <td class="${cls(s.pct5)}">${sign(s.pct5)}</td><td class="${cls(s.pct10)}">${sign(s.pct10)}</td>
      <td>${fnum(s.turnover,1)}</td><td>${fnum(s.amount)}</td><td>${fnum(s.vol_ratio)}</td>
      <td>${patBadges(s.pats)}</td></tr>`;
  });
  h+=`</tbody></table>`;
  document.getElementById('mktTable').innerHTML=h||'<div class="note">无匹配股票</div>';
  document.getElementById('mktPage').textContent=`第 ${mktPage+1}/${pages} 页 · 共 ${arr.length} 只`;
  document.querySelectorAll('#mktTable th').forEach(th=>th.onclick=()=>{
    const k=th.dataset.k;
    if(mktSort===k)mktAsc=!mktAsc; else {mktSort=k;mktAsc=false;}
    mktPage=0; renderMkt();
  });
}
document.getElementById('mktSearch').oninput=()=>{mktPage=0;renderMkt()};
document.getElementById('mktBoard').onchange=()=>{mktPage=0;renderMkt()};
document.getElementById('mktPrev').onclick=()=>{if(mktPage>0){mktPage--;renderMkt()}};
document.getElementById('mktNext').onclick=()=>{mktPage++;renderMkt()};
renderMkt();

// ===== 预警（本机自定义规则 + 快照评估）=====
// 规则存 localStorage，不上传；首次将云端示例规则作为种子导入一次
const ALERT_KEY='astock_alerts_v1';
const ACODE={}; MKT.forEach(s=>{if(s.code)ACODE[s.code]=s;});  // 本地映射，避免依赖后定义的 CODE_INFO
function loadAlerts(){
  try{
    const raw=localStorage.getItem(ALERT_KEY);
    if(raw!==null)return JSON.parse(raw);
  }catch(e){}
  // 首次访问：把云端示例规则转成前端结构
  const seed=(DATA.alerts||[]).map(a=>({
    id:'seed_'+a.code, code:normCode(a.code), name:a.name,
    above:a.above, below:a.below, pct_up:a.pct_up, pct_down:a.pct_down, turnover:a.turnover,
    note:a.note||'', added:a.added||''
  }));
  try{localStorage.setItem(ALERT_KEY,JSON.stringify(seed));}catch(e){}
  return seed;
}
// 把规则同步给原生 App（WebView 注入 AndroidBridge 时生效），供后台服务评估；网页版无此对象则跳过
function syncToNative(arr){
  try{ if(window.AndroidBridge&&typeof window.AndroidBridge.syncAlerts==='function') window.AndroidBridge.syncAlerts(JSON.stringify(arr)); }catch(e){}
}
function saveAlerts(arr){ try{localStorage.setItem(ALERT_KEY,JSON.stringify(arr));}catch(e){} syncToNative(arr); }
let MYALERTS=loadAlerts();
syncToNative(MYALERTS); // 首次进入也把当前规则推给原生，保证后台服务拿到最新规则

// 原生 App 后台监控开关：仅在 AndroidBridge 注入时显示（即 APK 内）
(function(){
  const row=document.getElementById('nativeMonitorRow');
  const btn=document.getElementById('nativeToggle');
  const st=document.getElementById('nativeToggleState');
  if(!window.AndroidBridge||typeof window.AndroidBridge.isMonitoring!=='function')return; // 网页版隐藏
  row.style.display='flex';
  const refresh=()=>{
    let on=false;
    try{on=window.AndroidBridge.isMonitoring();}catch(e){}
    btn.textContent=on?'关闭后台通知':'开启后台通知';
    btn.style.background=on?'#8996a8':'#27c58a';
    st.textContent=on?'后台监控运行中：关闭页面后每10分钟检查，触发即发系统通知。':'关闭页面后仍每10分钟检查，触发时发系统通知。状态栏会显示常驻通知。';
  };
  refresh();
  btn.onclick=()=>{
    let on=false;
    try{on=window.AndroidBridge.isMonitoring();}catch(e){}
    if(on){ try{window.AndroidBridge.disableMonitor();}catch(e){} }
    else { try{window.AndroidBridge.enableMonitor();}catch(e){} }
    setTimeout(refresh,300);
  };
})();

function ruleSummary(r){
  const p=[];
  if(r.above!=null)p.push(`价格≥${r.above}`);
  if(r.below!=null)p.push(`价格≤${r.below}`);
  if(r.pct_up!=null)p.push(`涨幅≥${r.pct_up}%`);
  if(r.pct_down!=null)p.push(`跌幅≤${r.pct_down}%`);
  if(r.turnover!=null)p.push(`换手≥${r.turnover}%`);
  return p.length?p.join(' | '):'无规则';
}
// 代码规范化：sh600519 / 600519 → 600519
function normCode(c){ return String(c||'').replace(/^(sh|sz|bj)/i,'').replace(/\D/g,'').slice(0,6); }
// 用本快照行情评估规则，返回 {quote, hits, triggered}
function evalAlert(r){
  const q=ACODE[normCode(r.code)];
  if(!q)return {quote:null,hits:[],triggered:false};
  const price=q.price, pct=q.pct, turnover=q.turnover, hits=[];
  if(r.above!=null&&price>=r.above)hits.push(`现价 ${fnum(price)} ≥ ${r.above}`);
  if(r.below!=null&&price<=r.below)hits.push(`现价 ${fnum(price)} ≤ ${r.below}`);
  if(r.pct_up!=null&&pct>=r.pct_up)hits.push(`涨幅 ${sign(pct)}% ≥ ${r.pct_up}%`);
  if(r.pct_down!=null&&pct<=r.pct_down)hits.push(`涨幅 ${sign(pct)}% ≤ ${r.pct_down}%`);
  if(r.turnover!=null&&turnover>=r.turnover)hits.push(`换手 ${fnum(turnover,1)}% ≥ ${r.turnover}%`);
  return {quote:q,hits,triggered:hits.length>0};
}
function renderAlerts(){
  const box=document.getElementById('alerts');
  const intro=document.getElementById('alertIntro');
  const trig=MYALERTS.filter(r=>evalAlert(r).triggered).length;
  intro.innerHTML=MYALERTS.length?
    `共 <b>${MYALERTS.length}</b> 条规则（本机保存），其中 <b style="color:#ff9b95">${trig} 条已触发</b>。状态按本快照行情（${DATA.quote_date} 收盘）评估。`:
    '还没有预警规则。在下方输入股票代码和条件即可添加，规则保存在本机。';
  if(!MYALERTS.length){box.innerHTML='';return;}
  let h=`<table><thead><tr><th>名称</th><th>代码</th><th>现价</th><th>涨幅</th><th>规则</th><th>状态</th><th>备注</th><th>操作</th></tr></thead><tbody>`;
  MYALERTS.forEach(r=>{
    const e=evalAlert(r), q=e.quote;
    const st=e.triggered?'<span class="badge fire">已触发</span>':'<span class="badge warn">未触发</span>';
    const nm=q?q.name:r.name, price=q?q.price:null, pct=q?q.pct:null;
    h+=`<tr><td>${slink(r.code,nm)}</td><td>${r.code}</td><td>${price!=null?fnum(price):'-'}</td>
      <td class="${cls(pct)}">${pct!=null?sign(pct)+'%':'-'}</td><td style="text-align:left">${ruleSummary(r)}</td>
      <td>${st}</td><td style="text-align:left">${r.note||''}</td>
      <td><button class="btn ghost" data-del="${r.id}" style="padding:2px 8px;font-size:11px;color:#ff9b95">删</button></td></tr>`;
    if(e.hits.length)h+=`<tr><td colspan="8" style="text-align:left;color:#ff9b95">　↳ ${e.hits.join('；')}</td></tr>`;
  });
  h+='</tbody></table>';
  // 窄屏卡片
  h+=MYALERTS.map(r=>{
    const e=evalAlert(r), q=e.quote;
    const st=e.triggered?'<span class="badge fire">已触发</span>':'<span class="badge warn">未触发</span>';
    const nm=q?q.name:r.name, price=q?q.price:null, pct=q?q.pct:null;
    return `<div class="alert-card">
      <div class="ac-head"><span class="ac-name">${slink(r.code,nm)} <span style="color:var(--muted);font-size:11px">${r.code}</span></span>${st}</div>
      <div class="ac-row">现价 <b class="${cls(pct)}">${price!=null?fnum(price)+' ('+sign(pct)+'%)':'-'}</b></div>
      <div class="ac-row">规则 <b>${ruleSummary(r)}</b></div>
      ${r.note?`<div class="ac-row">备注 <b>${r.note}</b></div>`:''}
      ${e.hits.length?`<div class="ac-hits">↳ ${e.hits.join('；')}</div>`:''}
      <div class="ac-row" style="margin-top:6px"><button class="btn ghost" data-del="${r.id}" style="padding:3px 10px;font-size:11px;color:#ff9b95">删除此规则</button></div>
    </div>`;
  }).join('');
  box.innerHTML=h;
  box.querySelectorAll('[data-del]').forEach(b=>b.onclick=()=>{
    MYALERTS=MYALERTS.filter(x=>x.id!==b.dataset.del);
    saveAlerts(MYALERTS); renderAlerts();
  });
}
// 输入代码/名称时实时提示匹配股票
document.getElementById('afCode').oninput=e=>{
  const kw=e.target.value.trim().toLowerCase();
  const nm=document.getElementById('afName');
  if(!kw){nm.textContent='';return;}
  const hit=MKT.find(s=>s.code===kw||(s.name&&s.name.toLowerCase()===kw))||
            MKT.find(s=>s.code.includes(kw)||(s.name&&s.name.toLowerCase().includes(kw)));
  nm.textContent=hit?`${hit.name}`:'未匹配';
  nm.dataset.code=hit?hit.code:'';
};
document.getElementById('afAdd').onclick=()=>{
  const ci=document.getElementById('afCode');
  let code=(ci.dataset.code||ci.value.trim());
  const g=id=>{const v=document.getElementById(id).value.trim();return v===''?null:parseFloat(v);};
  const above=g('afAbove'),below=g('afBelow'),pct_up=g('afPctUp'),pct_down=g('afPctDown'),turnover=g('afTurnover');
  const note=document.getElementById('afNote').value.trim();
  // 若输入的是名称，确认解析成代码
  const hit=MKT.find(s=>s.code===code)||MKT.find(s=>s.name===code);
  if(hit)code=hit.code;
  if(!/^\d{6}$/.test(code)){alert('请输入6位股票代码或从下拉匹配的名称');return;}
  if([above,below,pct_up,pct_down,turnover].every(v=>v==null)){alert('至少填写一个预警条件');return;}
  const q=ACODE[code];
  MYALERTS.push({
    id:'u_'+Date.now()+'_'+Math.floor(Math.random()*1000),
    code, name:q?q.name:(hit?hit.name:code),
    above,below,pct_up,pct_down,turnover,note,
    added:new Date().toLocaleString('zh-CN')
  });
  saveAlerts(MYALERTS);
  ['afCode','afAbove','afBelow','afPctUp','afPctDown','afTurnover','afNote'].forEach(id=>document.getElementById(id).value='');
  document.getElementById('afName').textContent='';document.getElementById('afCode').dataset.code='';
  renderAlerts();
};
renderAlerts();

// ===== 预警触发弹窗通知 =====
const MON_KEY='astock_alert_monitor_v1';
const FIRED_KEY='astock_alert_fired_v1';
let monitorOn=localStorage.getItem(MON_KEY)==='1';
let liveQuote={};                       // 最新行情 code -> {price,pct,turnover}
const CHECK_MS=10*60*1000;              // 每10分钟检查，与线上刷新节奏对齐
let checkTimer=null;

function firedSet(){ try{return new Set(JSON.parse(sessionStorage.getItem(FIRED_KEY)||'[]'));}catch(e){return new Set();} }
function markFired(sig){ try{const s=firedSet();s.add(sig);sessionStorage.setItem(FIRED_KEY,JSON.stringify([...s]));}catch(e){} }
function ruleSig(r){ return [normCode(r.code),r.above,r.below,r.pct_up,r.pct_down,r.turnover].join('|'); }

// 用最新行情评估（优先实时拉取的行情，否则用快照）
function evalLive(r){
  const c=normCode(r.code);
  const q=liveQuote[c]||ACODE[c];
  if(!q)return {hits:[],q:null};
  const price=q.price,pct=q.pct,turnover=q.turnover,hits=[];
  if(r.above!=null&&price>=r.above)hits.push(`价格 ${fnum(price)} ≥ ${r.above}`);
  if(r.below!=null&&price<=r.below)hits.push(`价格 ${fnum(price)} ≤ ${r.below}`);
  if(r.pct_up!=null&&pct>=r.pct_up)hits.push(`涨幅 ${sign(pct)}% ≥ ${r.pct_up}%`);
  if(r.pct_down!=null&&pct<=r.pct_down)hits.push(`涨幅 ${sign(pct)}% ≤ ${r.pct_down}%`);
  if(r.turnover!=null&&turnover>=r.turnover)hits.push(`换手 ${fnum(turnover,1)}% ≥ ${r.turnover}%`);
  return {hits,q};
}
function showAlertPopup(items){
  const body=document.getElementById('alertNotifyBody');
  const qd=liveQuote.__date||DATA.quote_date;
  body.innerHTML=`<div style="font-size:12px;color:var(--muted);margin-bottom:10px">检测到 <b style="color:#ff9b95">${items.length}</b> 条预警触发 · 行情截止 ${qd}</div>`+
    items.map(it=>`<div class="alert-card" style="margin-bottom:8px">
      <div class="ac-head"><span class="ac-name">${it.name} <span style="color:var(--muted);font-size:11px">${it.code}</span></span><span class="badge fire">已触发</span></div>
      ${it.hits.map(h=>`<div class="ac-hits">↳ ${h}</div>`).join('')}
      <div class="ac-row">现价 <b class="${cls(it.q.pct)}">${fnum(it.q.price)} (${sign(it.q.pct)}%)</b> · 换手 ${fnum(it.q.turnover,1)}%</div>
    </div>`).join('')+
    `<button class="btn" id="alertNotifyOk" style="width:100%;margin-top:6px;background:#ef5c63;color:#fff">知道了</button>`;
  document.getElementById('alertMask').classList.add('show');
  document.getElementById('alertNotifyOk').onclick=closeAlertPopup;
  if('Notification' in window && Notification.permission==='granted'){
    try{ new Notification('A股看板预警',{body:items.map(i=>i.name+'：'+i.hits.join('，')).join('\n')}); }catch(e){}
  }
}
function closeAlertPopup(){ document.getElementById('alertMask').classList.remove('show'); }
document.getElementById('alertMaskClose').onclick=closeAlertPopup;
document.getElementById('alertMask').addEventListener('click',e=>{if(e.target.id==='alertMask')closeAlertPopup();});

async function checkAlerts(popup){
  const items=[], fired=firedSet();
  for(const r of MYALERTS){
    const e=evalLive(r);
    if(e.hits.length){
      const sig=ruleSig(r);
      if(!fired.has(sig)){
        items.push({code:normCode(r.code),name:e.q?e.q.name:r.name,hits:e.hits,q:e.q});
        markFired(sig);   // 同一规则本次会话只弹一次
      }
    }
  }
  if(popup&&items.length)showAlertPopup(items);
  return items;
}
async function fetchLatest(){
  try{
    const sc=new URLSearchParams(location.search).get('sharecode');
    // 加时间戳 + no-store，双重绕过 Service Worker 的 Cache Storage，避免监控一直读旧快照
    const url='data.json?'+(sc?'sharecode='+encodeURIComponent(sc)+'&':'')+'_t='+Date.now();
    const resp=await fetch(url,{cache:'no-store'});
    const d=await resp.json();
    (d.screen||[]).forEach(s=>{ if(s.code)liveQuote[s.code]={name:s.name,price:s.price,pct:s.pct,turnover:s.turnover}; });
    liveQuote.__date=d.quote_date;
    return true;
  }catch(e){ return false; }
}
async function monitorTick(){
  const ok=await fetchLatest();
  if(ok){ await checkAlerts(true); }
}
function setMonitor(on){
  monitorOn=on;
  localStorage.setItem(MON_KEY,on?'1':'0');
  const btn=document.getElementById('alertToggle');
  const st=document.getElementById('alertToggleState');
  if(on){
    btn.textContent='关闭触发提醒'; btn.style.background='#8996a8';
    st.innerHTML=`已开启 · 每10分钟检查最新行情，触发即弹窗（行情截止 ${DATA.quote_date}）。页面需保持打开。`;
    if(checkTimer)clearInterval(checkTimer);
    monitorTick();                       // 立即检查一次
    checkTimer=setInterval(monitorTick,CHECK_MS);
    if('Notification' in window && Notification.permission==='default')Notification.requestPermission().catch(()=>{});
  }else{
    btn.textContent='开启触发提醒'; btn.style.background='#2ea043';
    st.textContent='已关闭。开启后，页面保持打开时每10分钟检查一次最新行情，规则触发即弹窗提醒。';
    if(checkTimer){clearInterval(checkTimer);checkTimer=null;}
  }
}
document.getElementById('alertToggle').onclick=()=>setMonitor(!monitorOn);
if(monitorOn)setMonitor(true);

// ===== K线图 =====
const kg=document.getElementById('klineGrid');
const kEntries=Object.entries(DATA.kline);
kg.innerHTML=kEntries.map(([sym,k],i)=>
  `<div class="card"><h2>${k.name} (${k.code})</h2><div id="kline${i}" class="chart"></div></div>`).join('');
kEntries.forEach(([sym,k],i)=>{
  const chart=echarts.init(document.getElementById('kline'+i),'dark');
  const vols=k.vol||k.ohlc.map(()=>0);
  // 成交量柱：涨红跌绿（收>=开为红）
  const volData=vols.map((v,j)=>({
    value:v,
    itemStyle:{color: k.ohlc[j][1]>=k.ohlc[j][0] ? '#ef5c63' : '#27c58a'}
  }));
  chart.setOption({
    backgroundColor:'transparent',
    grid:[
      {left:50,right:12,top:12,height:'55%'},
      {left:50,right:12,top:'68%',height:'18%'}
    ],
    xAxis:[
      {type:'category',data:k.dates,gridIndex:0,axisLabel:{show:false},axisTick:{show:false}},
      {type:'category',data:k.dates,gridIndex:1,axisLabel:{color:'#8996a8',rotate:30}}
    ],
    yAxis:[
      {scale:true,gridIndex:0,axisLabel:{color:'#8996a8'},splitLine:{lineStyle:{color:'#243041'}}},
      {gridIndex:1,axisLabel:{color:'#8996a8',fontSize:9},splitLine:{show:false},name:'量(万股)',nameTextStyle:{color:'#8996a8',fontSize:9}}
    ],
    tooltip:{trigger:'axis',axisPointer:{type:'cross',link:[{xAxisIndex:'all'}]}},
    series:[{
      type:'candlestick',data:k.ohlc,xAxisIndex:0,yAxisIndex:0,
      itemStyle:{color:'#ef5c63',color0:'#27c58a',borderColor:'#ef5c63',borderColor0:'#27c58a'}
    },{
      type:'bar',data:volData,xAxisIndex:1,yAxisIndex:1,barWidth:'60%'
    }]
  });
});

// ===== 手机端：为每个可横向滚动的表格加滑动提示 =====
document.querySelectorAll('.tbl-wrap').forEach(w=>{
  const hint=document.createElement('div');
  hint.className='swipe-hint';
  hint.textContent='← 左右滑动查看完整表格 →';
  w.parentNode.insertBefore(hint,w.nextSibling);
});

window.addEventListener('resize',()=>{
  hc.resize();
  kEntries.forEach((_,i)=>{const c=echarts.getInstanceByDom(document.getElementById('kline'+i));if(c)c.resize()});
  if(detailCharts.kv)detailCharts.kv.resize();
  if(detailCharts.m)detailCharts.m.resize();
});

// ===== 个股详情弹窗（K线 + 成交量 + 分时）=====
let DETAIL=null;          // 解压后的全市场详情数据
let detailLoading=false;
const detailCharts={kv:null,m:null,hq:null};

// 代码 -> 名称/现价/涨幅（从全市场表数据建立）
const CODE_INFO={};
MKT.forEach(s=>{ if(s.code) CODE_INFO[s.code]=s; });
// 补充 sym_map 反查
const SYM_MAP=DATA.sym_map||{};

function symOf(code){ return SYM_MAP[code]; }

async function loadDetail(){
  if(DETAIL)return DETAIL;
  if(detailLoading)return null;
  detailLoading=true;
  try{
    // 静态托管平台需带 sharecode 才能访问附属资源，从当前 URL 提取并附加
    const sc=new URLSearchParams(location.search).get('sharecode');
    const qs=sc?('?sharecode='+encodeURIComponent(sc)):'';
    // 主路径：明文 JSON（Pages/Fastly 自动 gzip 传输、浏览器原生解压），
    // 不依赖 DecompressionStream，兼容不支持该 API 的旧版手机浏览器 / WebView
    try{
      const resp=await fetch('detail.json'+qs, {cache:'no-store'});
      if(resp.ok){
        const obj=await resp.json();
        if(obj && obj.d && typeof obj.d==='object'){ DETAIL=obj; return DETAIL; }
      }
    }catch(pe){ console.warn('detail.json 读取失败，回退旧版 gz',pe); }
    // 回退路径：旧版 gzip 文件，仅在浏览器支持 DecompressionStream 时可解析
    const resp=await fetch('detail.json.gz'+qs, {cache:'no-store'});
    if(!resp.ok)throw new Error('HTTP '+resp.status);
    const buf=await resp.arrayBuffer();
    const bytes=new Uint8Array(buf);
    let text=null;
    // 鲁棒处理：有的静态服务器会自动解压 .gz 并加 Content-Encoding，
    // 此时 buf 已是明文 JSON；有的则原样返回 gzip 字节。两种都兼容。
    const rawText=new TextDecoder().decode(bytes);
    if(rawText.trimStart().startsWith('{')){
      text=rawText;  // 已被服务器自动解压
    }else if(typeof DecompressionStream!=='undefined'){
      try{
        const ds=new DecompressionStream('gzip');
        text=await new Response(new Blob([buf]).stream().pipeThrough(ds)).text();
      }catch(de){
        throw de;  // gzip 解压失败不静默当乱码 JSON 解析
      }
    }else{
      throw new Error('浏览器不支持 gzip 解压且 detail.json 不可用');
    }
    DETAIL=JSON.parse(text);
    return DETAIL;
  }catch(e){
    console.error('详情数据加载失败',e);
    return null;
  }finally{ detailLoading=false; }
}

// 5分钟线时间轴标签：优先使用后端从新浪 day 字段提取的真实时间（只含当天，不含上一交易日尾盘）；
// 兜底标准 A 股时段（上午 09:35-11:30 共24根，下午 13:05-15:00 共24根）
function minuteLabels(){
  if(DETAIL && Array.isArray(DETAIL.mtime) && DETAIL.mtime.length)return DETAIL.mtime;
  const labels=[];
  for(let i=0;i<N_MIN;i++){
    const t=i<24 ? (9*60+35+i*5) : (13*60+5+(i-24)*5);
    const hh=Math.floor(t/60), mm=t%60;
    labels.push(`${String(hh).padStart(2,'0')}:${String(mm).padStart(2,'0')}`);
  }
  return labels;
}
const N_MIN=48;

function openDetail(code){
  const sym=symOf(code);
  const info=CODE_INFO[code]||{};
  const name=info.name||code;
  const mask=document.getElementById('detailMask');
  mask.classList.add('show');
  document.getElementById('detailTitle').innerHTML=`${esc(name)}<small>${code} · ${esc(info.board||'')}</small>${info.industry&&info.industry!=='未分类'?`<span class="modal-badge">${esc(info.industry)}</span>`:''}`;
  document.getElementById('detailBody').innerHTML='<div class="detail-loading">正在加载个股详情数据…</div>';
  loadDetail().then(d=>{
    if(!d){
      document.getElementById('detailBody').innerHTML='<div class="detail-loading">详情数据加载失败，请刷新页面重试</div>';
      return;
    }
    if(!sym||!d.d||!d.d[sym]){
      document.getElementById('detailBody').innerHTML='<div class="detail-loading">暂无该股详情数据</div>';
      return;
    }
    renderDetail(sym,code,name,info,d);
  });
}

function renderDetail(sym,code,name,info,d){
  const arr=d.d[sym]; // [o,h,l,c,v,mp,mv]
  const [o,h,l,c,v,mp,mv]=arr;
  // OHLC 转 ECharts candlestick [open, close, low, high]；缺失日期保留 null，禁止造假K线
  const ohlc=o.map((_,i)=>(o[i]==null||c[i]==null||l[i]==null||h[i]==null)?null:[o[i],c[i],l[i],h[i]]);
  const pct=info.pct;
  document.getElementById('detailBody').innerHTML=`
    <div class="detail-kpi">
      <span>现价 <b class="${cls(pct)}">${fnum(info.price)}</b></span>
      <span>涨幅 <b class="${cls(pct)}">${sign(pct)}%</b></span>
      <span>10日 <b class="${cls(info.pct10)}">${info.pct10==null?'--':sign(info.pct10)+'%'}</b></span>
      <span>20日 <b class="${cls(info.pct20)}">${info.pct20==null?'--':sign(info.pct20)+'%'}</b></span>
      <span>换手 <b>${fnum(info.turnover,1)}%</b></span>
      <span>成交额 <b>${fnum(info.amount)}亿</b></span>
      <span>量比 <b>${fnum(info.vol_ratio)}</b></span>
    </div>
    <div class="detail-tabs">
      <div class="dtab active" data-pane="std">标准图表</div>
      <div class="dtab" data-pane="hq">高级图表（MA/MACD/VOL）</div>
    </div>
    <div id="paneStd">
      <div class="chart-label">日K矩阵 · MA5 / MA10 / MA20 <span>近 ${c.length} 个交易日 · 可拖动缩放，成交量同步联动</span></div>
      <div id="detailKV" class="detail-chart" style="height:420px"></div>
      <div class="chart-label">分时走势 <span>${(DETAIL&&DETAIL.minute_date)||DATA.live_date||DATA.quote_date} 当日 5 分钟线，仅含当日真实时段</span></div>
      <div id="detailM" class="detail-chart mini"></div>
    </div>
    <div id="paneHQ" style="display:none">
      <div class="chart-label">交互式K线 <span>可缩放拖拽 · MA / MACD / VOL 指标</span></div>
      <div id="detailHQ"><div class="hq-loading">切换到高级图表后加载…</div></div>
    </div>
    <div class="note">日K线/成交量 ${DATA.kline_live
      ? `<b style="color:#27c58a">含当日实时bar ${DATA.live_date}（盘中随价重算，该bar未收盘）</b>`
      : `截至 ${DATA.quote_date} 收盘`}；停牌/未上市日期留空不补值。分时为 ${(DETAIL&&DETAIL.minute_date)||DATA.live_date||DATA.quote_date} 真实 5 分钟 K 线（<b style="color:#27c58a">更新至 ${(DETAIL&&DETAIL.minute_updated)||'--:--'}</b>，盘中定时重抓，已剔除上一交易日尾盘）。均为静态快照，非逐秒实时。仅供参考，不构成投资建议。</div>`;
  // 保存当前股票数据，供高级图表使用
  window.__hqCtx={code,name,arr,dates:d.dates};
  detailCharts.hq=null;
  // 绑定tab切换
  document.querySelectorAll('#detailBody .dtab').forEach(t=>{
    t.onclick=()=>{
      document.querySelectorAll('#detailBody .dtab').forEach(x=>x.classList.remove('active'));
      t.classList.add('active');
      const pane=t.dataset.pane;
      document.getElementById('paneStd').style.display=pane==='std'?'block':'none';
      document.getElementById('paneHQ').style.display=pane==='hq'?'block':'none';
      if(pane==='std'){
        if(detailCharts.kv)detailCharts.kv.resize();
        if(detailCharts.m)detailCharts.m.resize();
      }else{
        renderHQChart();
      }
    };
  });
  // K线 + 成交量 + MA5/10/20：与主线龙头工作台同一套 ECharts 视觉参数
  const K_UP='#ef5c63', K_DOWN='#21b982', V_UP='#b74850', V_DOWN='#218d68';
  const MA_COLORS=['#e8bd66','#72a5ff','#b68cff'];
  function movingAvg(values,n){
    const out=[];let sum=0,count=0;
    for(let i=0;i<values.length;i++){
      const v=Number(values[i]);
      if(values[i]!==null&&Number.isFinite(v)){sum+=v;count++;}
      if(i>=n){const old=Number(values[i-n]);if(values[i-n]!==null&&Number.isFinite(old)){sum-=old;count--;}}
      out.push(i>=n-1&&count===n?+(sum/n).toFixed(3):null);
    }
    return out;
  }
  const ma5=movingAvg(c,5),ma10=movingAvg(c,10),ma20=movingAvg(c,20);
  if(detailCharts.kv){detailCharts.kv.dispose();detailCharts.kv=null;}
  detailCharts.kv=echarts.init(document.getElementById('detailKV'),'dark');
  const volData=v.map((x,i)=>({value:(x==null?null:x),itemStyle:{color:Number(c[i])>=Number(o[i])?V_UP:V_DOWN}}));
  const tipStyle={backgroundColor:'#111923',borderColor:'#354256',textStyle:{color:'#edf2f7',fontSize:11}};
  detailCharts.kv.setOption({
    backgroundColor:'transparent',
    animation:false,
    textStyle:{fontFamily:'Inter,Microsoft YaHei,sans-serif'},
    axisPointer:{link:[{xAxisIndex:'all'}]},
    grid:[
      {left:52,right:12,top:12,height:'58%'},
      {left:52,right:12,top:'74%',height:'16%'}
    ],
    xAxis:[
      {type:'category',data:d.dates,gridIndex:0,axisLine:{lineStyle:{color:'#283446'}},axisLabel:{show:false},axisTick:{show:false},splitLine:{show:false}},
      {type:'category',data:d.dates,gridIndex:1,axisLine:{lineStyle:{color:'#283446'}},axisLabel:{color:'#75859a',rotate:30,fontSize:10}}
    ],
    yAxis:[
      {scale:true,gridIndex:0,axisLabel:{color:'#75859a',fontSize:10},axisLine:{show:false},axisTick:{show:false},splitLine:{show:true,lineStyle:{color:'#1b2633',type:'dashed'}}},
      {gridIndex:1,axisLabel:{color:'#75859a',fontSize:9},axisLine:{show:false},axisTick:{show:false},splitLine:{show:false},name:'量(万股)',nameTextStyle:{color:'#75859a',fontSize:9}}
    ],
    dataZoom:[
      {type:'inside',xAxisIndex:[0,1],start:50,end:100,zoomOnMouseWheel:true,moveOnMouseMove:true}
    ],
    tooltip:{trigger:'axis',axisPointer:{type:'cross',link:[{xAxisIndex:'all'}]},...tipStyle,
      formatter:params=>{
        if(!params||!params.length)return '';
        const i=params[0].dataIndex;
        const kp=params.find(p=>p.seriesType==='candlestick');
        const vp=params.find(p=>p.seriesType==='bar');
        const ohlcV=kp?kp.data:null;
        let s=`<div style="font-size:12px;color:#edf2f7">${d.dates[i]||''}</div>`;
        if(ohlcV&&ohlcV[0]!=null){const col=ohlcV[1]>=ohlcV[0]?K_UP:K_DOWN;
          s+=`<div style="font-size:11px">开 <b style="color:${col}">${fnum(ohlcV[0])}</b> 高 <b style="color:${col}">${fnum(ohlcV[3])}</b> 低 <b style="color:${col}">${fnum(ohlcV[2])}</b> 收 <b style="color:${col}">${fnum(ohlcV[1])}</b></div>`;}
        else s+=`<div style="font-size:11px;color:#8996a8">停牌 / 无交易数据</div>`;
        const maRows=[['MA5',ma5[i],MA_COLORS[0]],['MA10',ma10[i],MA_COLORS[1]],['MA20',ma20[i],MA_COLORS[2]]]
          .filter(x=>x[1]!=null).map(x=>`<span style="color:${x[2]}">${x[0]} ${fnum(x[1])}</span>`).join('　');
        if(maRows)s+=`<div style="font-size:10px;margin-top:3px">${maRows}</div>`;
        if(vp&&vp.value!=null){s+=`<div style="font-size:11px;margin-top:3px">量 <b>${fnum(vp.value,0)} 万股</b></div>`;}
        return s;
      }},
    series:[
      {name:'日K',type:'candlestick',data:ohlc,xAxisIndex:0,yAxisIndex:0,
        itemStyle:{color:K_UP,color0:K_DOWN,borderColor:K_UP,borderColor0:K_DOWN},barWidth:'62%'},
      ...[['MA5',ma5],['MA10',ma10],['MA20',ma20]].map(([nm,arr],idx)=>({
        name:nm,type:'line',data:arr,xAxisIndex:0,yAxisIndex:0,showSymbol:false,smooth:false,
        lineStyle:{width:1.2,color:MA_COLORS[idx]},itemStyle:{color:MA_COLORS[idx]}
      })),
      {name:'成交量',type:'bar',data:volData,xAxisIndex:1,yAxisIndex:1,barWidth:'62%'}
    ]
  });
  // 分时图（与工作台同色系）
  if(detailCharts.m){detailCharts.m.dispose();detailCharts.m=null;}
  detailCharts.m=echarts.init(document.getElementById('detailM'),'dark');
  const labels=minuteLabels();
  const base=(c.length>1&&c[c.length-2]!=null)?c[c.length-2]:(mp.find(x=>x!=null)||1);
  detailCharts.m.setOption({
    backgroundColor:'transparent',
    animation:false,
    grid:{left:52,right:12,top:8,bottom:24},
    xAxis:{type:'category',data:labels,axisLabel:{color:'#75859a',fontSize:10,interval:11},axisLine:{lineStyle:{color:'#283446'}}},
    yAxis:{scale:true,axisLabel:{color:'#75859a',fontSize:10},splitLine:{lineStyle:{color:'#1b2633',type:'dashed'}},axisLine:{show:false}},
    tooltip:{trigger:'axis',...tipStyle},
    series:[{
      type:'line',data:mp,showSymbol:false,smooth:false,connectNulls:false,
      lineStyle:{color:'#72a5ff',width:1.8},itemStyle:{color:'#72a5ff'},
      areaStyle:{color:new echarts.graphic.LinearGradient(0,0,0,1,[{offset:0,color:'rgba(114,165,255,.30)'},{offset:1,color:'rgba(114,165,255,0)'}])},
      markLine:{silent:true,symbol:'none',data:[{yAxis:base,lineStyle:{color:'#5f6e82',type:'dashed'},label:{show:false}}]}
    }]
  });
}

// ===== 高级图表 HQChart（按需加载，带MA/MACD/VOL指标）=====
let hqLibLoading=false, hqLibReady=false;
const HQ_SCRIPTS=['jquery.min.js','hqchart.js','hqchart.network.js','hqchart.complier.js','hqchart.indexdata.js','hqchart.style.js'];
function loadHQLib(cb){
  if(hqLibReady||typeof JSChart!=='undefined'){hqLibReady=true;cb();return;}
  if(hqLibLoading){const w=setInterval(()=>{if(hqLibReady){clearInterval(w);cb();}},200);return;}
  hqLibLoading=true;
  let i=0;
  const next=()=>{
    if(i>=HQ_SCRIPTS.length){hqLibReady=true;cb();return;}
    const s=document.createElement('script');
    s.src=HQ_SCRIPTS[i];
    s.onload=()=>{i++;next();};
    s.onerror=()=>{i++;next();};
    document.head.appendChild(s);
  };
  next();
}
function toHQData(arr,dates){
  const [o,h,l,c,v]=[arr[0],arr[1],arr[2],arr[3],arr[4]];
  const rows=[];
  for(let i=0;i<c.length;i++){
    // 跳过停牌/缺失日（null），不给高级图表喂假K线
    if(c[i]==null||o[i]==null||h[i]==null||l[i]==null)continue;
    const dt=parseInt((dates[i]||'').replace(/-/g,''))||20000101;
    const prev=(i>0&&c[i-1]!=null)?c[i-1]:o[i];
    const vol=Math.round((v[i]||0)*1e4);
    rows.push([dt,prev,o[i],h[i],l[i],c[i],vol,Math.round(vol*c[i])]);
  }
  return rows;
}
function renderHQChart(){
  const ctx=window.__hqCtx;
  if(!ctx)return;
  const box=document.getElementById('detailHQ');
  box.innerHTML='<div class="hq-loading">正在加载高级图表引擎…</div>';
  loadHQLib(()=>{
    try{
      if(typeof JSChart==='undefined'){box.innerHTML='<div class="hq-loading">高级图表加载失败，请刷新重试</div>';return;}
      const black=HQChartStyle.GetStyleConfig(STYLE_TYPE_ID.BLACK_ID);
      if(black){
        black.BGColor='#090d13';
        black.EmptyBarBGColor='#090d13';
        black.UpBarColor='#ef5c63';
        black.DownBarColor='#21b982';
      }
      JSChart.SetStyle(black);
      const symbol=ctx.code+'.'+(ctx.code[0]==='6'?'sh':'sz');
      const rows=toHQData(ctx.arr,ctx.dates);
      const option={
        Type:'历史K线图', Symbol:symbol,
        IsAutoUpdate:false,
        NetworkFilter:(data,callback)=>{
          if(data.Name==='KLineChartContainer::RequestHistoryData'||data.Name==='KLineChartContainer::RequestRealtimeData'){
            data.PreventDefault=true;
            callback({name:ctx.name,symbol:symbol,data:rows,ver:2.0});
          }
        },
        KLine:{Period:0,Right:0,MaxRequestDataCount:500,DragMode:1},
        Windows:[{Index:'MA'},{Index:'VOL'},{Index:'MACD'}],
        KLineTitle:{IsShowName:true,IsShowSettingInfo:false}
      };
      box.innerHTML='';
      if(detailCharts.hq){try{detailCharts.hq.Resize();}catch(e){}}
      const chart=JSChart.Init(box,false,true);
      chart.SetOption(option);
      detailCharts.hq=chart;
    }catch(e){
      box.innerHTML='<div class="hq-loading">高级图表渲染异常：'+String(e).slice(0,60)+'</div>';
    }
  });
}

// 事件委托：点击任意股票名打开详情
document.addEventListener('click',e=>{
  const el=e.target.closest('.stock-link');
  if(el){ e.preventDefault(); openDetail(el.dataset.code); }
});
function closeDetail(){
  document.getElementById('detailMask').classList.remove('show');
}
document.getElementById('detailClose').onclick=closeDetail;
document.getElementById('detailMask').addEventListener('click',e=>{
  if(e.target.id==='detailMask')closeDetail();
});
document.addEventListener('keydown',e=>{if(e.key==='Escape')closeDetail();});

// ===== PWA：注册 Service Worker + 安装引导 =====
if('serviceWorker' in navigator){
  window.addEventListener('load',()=>{
    // 平台要求子资源带 sharecode，否则 403（SW 注册一直失败的根因）。
    // sharecode 通过注册 URL 传入，sw.js 内用 self.location.search 读取并给预缓存资源补参。
    const swSc=new URLSearchParams(location.search).get('sharecode');
    navigator.serviceWorker.register('sw.js'+(swSc?'?sharecode='+encodeURIComponent(swSc):'')).catch(()=>{});
    // manifest / apple-touch-icon 同样需要带 sharecode，否则 PWA 安装相关 403
    try{
      const msc=new URLSearchParams(location.search).get('sharecode');
      if(msc){
        const m=document.querySelector('link[rel="manifest"]');
        if(m) m.href='manifest.json?sharecode='+encodeURIComponent(msc);
        const a=document.querySelector('link[rel="apple-touch-icon"]');
        if(a) a.href='icon-192.png?sharecode='+encodeURIComponent(msc);
      }
    }catch(e){}
  });
}
// 捕获安装事件，提供"添加到主屏幕"按钮
let deferredPrompt=null;
const installBar=document.getElementById('installBar');
const installBtn=document.getElementById('installBtn');
window.addEventListener('beforeinstallprompt',e=>{
  e.preventDefault();
  deferredPrompt=e;
  if(installBar && !isStandalone())installBar.style.display='flex';
});
if(installBtn){
  installBtn.addEventListener('click',async()=>{
    if(!deferredPrompt)return;
    deferredPrompt.prompt();
    const {outcome}=await deferredPrompt.userChoice;
    if(outcome==='accepted'&&installBar)installBar.style.display='none';
    deferredPrompt=null;
  });
}
function isStandalone(){
  return window.matchMedia('(display-mode: standalone)').matches || window.navigator.standalone===true;
}
const installClose=document.getElementById('installClose');
if(installClose)installClose.addEventListener('click',()=>{if(installBar)installBar.style.display='none';});
if(isStandalone()&&installBar)installBar.style.display='none';
