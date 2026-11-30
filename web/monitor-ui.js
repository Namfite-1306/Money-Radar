"use strict";
let monitorRevision = -1, monitorDirty = false, reportVersion = 0;
let monitorReportKey = "", reportBusy = false, contextBusy = false, contextRequest = 0;
let monitorEditVersion = 0, monitorSaveRequest = 0;
const monitorCoverage = new Intl.NumberFormat("vi-VN",{style:"percent",maximumFractionDigits:1});

function marketMonitorFacts(monitor) {
  if (!monitor) return {valid:null,catalog:null,buy:null,sell:null,watched:null,latest:null};
  const rows = monitor.stocks || [], prefs = monitor.preferences || {};
  const configured = [prefs.min_net,prefs.min_ratio,prefs.min_coverage].every(value=>typeof value === "number" && Number.isFinite(value));
  const qualifies = row=>Number.isFinite(row.pressure) && Number.isFinite(row.pressure_ratio) && Number.isFinite(row.coverage) &&
    row.coverage>=prefs.min_coverage && Math.abs(row.pressure)>=prefs.min_net && Math.abs(row.pressure_ratio)>=prefs.min_ratio;
  const stamps = rows.map(row=>row.observed).filter(stamp=>typeof stamp === "string" && Number.isFinite(Date.parse(stamp)));
  const latest = stamps.reduce((last,stamp)=>!last || Date.parse(stamp)>Date.parse(last) ? stamp : last,null);
  return {valid:rows.length,catalog:(monitor.catalog || []).length,
    buy:rows.length && configured ? rows.filter(row=>qualifies(row) && row.pressure>0).length : null,
    sell:rows.length && configured ? rows.filter(row=>qualifies(row) && row.pressure<0).length : null,
    watched:Array.isArray(prefs.symbols) ? new Set(prefs.symbols).size : null,latest};
}

function renderMonitorFacts(monitor) {
  const facts = marketMonitorFacts(monitor);
  $("monitor-valid-count").textContent=facts.valid === null ? "—" : count.format(facts.valid)+" / "+count.format(facts.catalog);
  for (const [id,key] of [["monitor-buy-count","buy"],["monitor-sell-count","sell"],["monitor-watch-count","watched"]])
    $(id).textContent=facts[key] === null ? "—" : count.format(facts[key]);
  $("monitor-facts-context").textContent = !monitor ? "Chưa tải được dữ liệu theo dõi." :
    (data.source === "demo" ? "Mô phỏng" : "SSI")+" · "+(data.day ? dayLabel(data.day) : "Chưa có phiên")+" · "+
    (facts.latest ? "Mẫu nội ngày mới nhất: "+observed(facts.latest)+" · UTC+7" : "Chưa có mẫu nội ngày; dấu — là chưa tính được, không phải bằng 0.");
  const prefs = monitor?.preferences;
  $("monitor-threshold-note").textContent = prefs ?
    "Điều kiện theo cấu hình đã lưu: |áp lực| ≥ "+money(prefs.min_net)+", |tỷ trọng| ≥ "+monitorCoverage.format(prefs.min_ratio)+
    ", độ phủ ≥ "+monitorCoverage.format(prefs.min_coverage)+". Mô phỏng giữ nguyên nhãn riêng và không bật thông báo SSI." : "Chưa tải được ngưỡng cảnh báo.";
}

function clearStockReport(message) {
  reportVersion++;contextRequest++;reportBusy=false;contextBusy=false;
  $("stock-report-content").textContent=message;
  $("report-load").disabled=Boolean(data?.cloud)||!data?.monitor;
  $("report-enrich").disabled=Boolean(data?.cloud)||data?.source!=="ssi";
}

function renderMarketMonitor() {
  loadReadiness();
  const key=JSON.stringify([data?.source,data?.day,data?.scope?.key]);
  if(monitorReportKey && monitorReportKey!==key)clearStockReport("Bộ lọc đã thay đổi. Hãy lập lại báo cáo cho phiên và nguồn đang chọn.");
  monitorReportKey=key;
  const m=data?.monitor;if(!m){
    renderMonitorFacts(null);
    $("monitor-urgent").hidden=true;
    $("monitor-table").replaceChildren(element("p","Chưa có dữ liệu theo dõi cho nguồn đang chọn.","monitor-empty"));
    $("monitor-coverage").textContent="Máy chủ chưa xuất bản dữ liệu theo dõi toàn thị trường. Cần cập nhật và xuất bản lại từ bộ thu.";
    for(const id of ["monitor-save","report-enrich","report-load"])$(id).disabled=true;
    return;
  }
  renderMonitorFacts(m);
  $("monitor-definition").textContent=m.definition + " Cửa sổ thực: 5 phút, cập nhật theo mốc 1 phút; mô phỏng cũ dùng mốc 15 phút.";
  const prefs=m.preferences;
  if(!monitorDirty && monitorRevision!==prefs.revision){
    $("monitor-symbols").value=prefs.symbols.join(", ");
    $("monitor-net").value=prefs.min_net/1e9;$("monitor-ratio").value=prefs.min_ratio*100;
    $("monitor-enabled").checked=prefs.enabled;monitorRevision=prefs.revision;
  }
  const cloud=Boolean(data.cloud);
  const demo = data.source === "demo";
  for (const id of ["monitor-save","monitor-symbols","monitor-net","monitor-ratio","monitor-enabled","monitor-reload"]) $(id).disabled = cloud || demo;
  $("report-enrich").disabled=cloud||data.source!=="ssi"||contextBusy;
  $("report-load").disabled=cloud||reportBusy||contextBusy;
  if(cloud)$("monitor-feedback").textContent="Bản cloud đọc dữ liệu đã xuất bản. Cấu hình cảnh báo và báo cáo bổ sung hiện thao tác trên máy bộ thu.";
  else if(demo)$("monitor-feedback").textContent="Mô phỏng không sửa danh mục hoặc bật thông báo SSI. Chuyển sang nguồn SSI để quản lý cấu hình thật.";
  else if($("monitor-feedback").textContent.startsWith("Mô phỏng không sửa"))$("monitor-feedback").textContent="";
  $("monitor-catalog").replaceChildren(...m.catalog.map(item=>new Option(item.symbol+" · "+item.board,item.symbol)));
  const search=$("monitor-search").value.trim().toUpperCase();
  const rows=m.stocks.filter(r=>r.symbol.includes(search)).sort((a,b)=>Number(prefs.symbols.includes(b.symbol))-Number(prefs.symbols.includes(a.symbol))||Math.abs(b.pressure)-Math.abs(a.pressure));
  $("monitor-empty-actions").hidden = Boolean(m.stocks.length);
  $("monitor-coverage").textContent=(data.source==="demo"?"Mô phỏng · ":"SSI · ")+m.stocks.length+" mã có cửa sổ hợp lệ / "+m.catalog.length+" cổ phiếu trong danh mục. Đang hiển thị "+Math.min(rows.length,100)+" mã gần nhất phù hợp bộ lọc.";
  if(!rows.length){
    $("monitor-table").replaceChildren(element("p",m.stocks.length?"Không có mã khớp tìm kiếm.":
      "Chưa có chuỗi giao dịch liên tục cho phiên này. Bộ thu cần chạy trong phiên; dữ liệu cuối ngày không thay thế chuỗi nội phiên.","monitor-empty"));
  }else{
    const table=element("table",undefined,"ranking");const head=table.createTHead().insertRow();
    ["Mã / mốc", "Áp lực ước lượng", "Tỷ trọng", "Biến động giá", "Độ phủ phân loại", "Danh mục", "Kiểm chứng"].forEach(text=>head.append(element("th",text)));
    const body=table.createTBody();
    for(const r of rows.slice(0,100)){
      const tr=body.insertRow();const th=element("th");th.scope="row";
      const button=element("button",r.symbol+" · "+r.slot);button.type="button";
      button.setAttribute("aria-label","Xem báo cáo "+r.symbol+" tại mốc "+r.slot);
      button.addEventListener("click",()=>{$("report-symbol").value=r.symbol;loadStockReport();$("stock-report-heading").scrollIntoView();});th.append(button);
      tr.append(th,element("td",money(r.pressure),direction(r.pressure)),element("td",percent.format(r.pressure_ratio)),
        element("td",percent.format(r.price_return),direction(r.price_return)),element("td",monitorCoverage.format(r.coverage)),
        element("td",prefs.symbols.includes(r.symbol)?"Đang theo dõi":"—"));
      const evidence=element("td");
      if(r.event_id){const link=element("button","Mở hồ sơ");link.type="button";link.addEventListener("click",async()=>{
        setView("evaluation");await loadMarketStudy();loadMarketDossier(r.event_id);
      });evidence.append(link);}else evidence.textContent="Chưa có sự kiện";
      tr.append(evidence);
    }
    $("monitor-table").replaceChildren(table);
  }
  const today=new Intl.DateTimeFormat("en-CA",{timeZone:"Asia/Ho_Chi_Minh",year:"numeric",month:"2-digit",day:"2-digit"}).format(new Date());
  const live=m.alerts.filter(r=>prefs.enabled&&r.watched&&data.source==="ssi"&&r.day===today&&
    Date.now()-Date.parse(r.observed)>=0&&Date.now()-Date.parse(r.observed)<180000);
  $("monitor-urgent").hidden=!live.length;
  if(live.length){
    const text="CẢNH BÁO DANH MỤC · "+live.slice(0,5).map(r=>r.symbol+" "+(r.pressure>0?"áp lực mua ":"áp lực bán ")+money(Math.abs(r.pressure))+" · "+r.slot).join(" / ")+". Nguyên nhân chưa được xác minh.";
    if($("monitor-urgent").textContent!==text)$("monitor-urgent").textContent=text;
  }
}

async function saveMonitor(event){
  event.preventDefault();if(!data?.monitor||data.cloud||data.source!=="ssi")return;
  const editVersion = monitorEditVersion, request = ++monitorSaveRequest;
  const controller = new AbortController(), timeout = setTimeout(()=>controller.abort(),12000);
  const button=$("monitor-save");button.disabled=true;$("monitor-feedback").textContent="Đang lưu…";
  try{
    const body={symbols:[...new Set($("monitor-symbols").value.toUpperCase().split(",").map(s=>s.trim()).filter(Boolean))],
      min_net:Number($("monitor-net").value)*1e9,min_ratio:Number($("monitor-ratio").value)/100,
      min_coverage:data.monitor.preferences.min_coverage,enabled:$("monitor-enabled").checked,revision:monitorRevision};
    const response=await fetch("/api/monitor-preferences",{method:"POST",headers:{"Content-Type":"application/json","X-Radar-Token":data.csrf_token},body:JSON.stringify(body),signal:controller.signal});
    const result=await response.json();if(!response.ok)throw new Error(result.error||"Không lưu được cấu hình.");
    if(request!==monitorSaveRequest)return;
    monitorDirty=monitorEditVersion!==editVersion;monitorRevision=monitorDirty ? result.revision : -1;
    if(data?.source!=="ssi")return;
    data.monitor.preferences=result;renderMarketMonitor();
    $("monitor-feedback").textContent=monitorDirty ? "Đã lưu bản vừa gửi. Các thay đổi mới đang nhập vẫn chưa lưu." :
      "Đã lưu trên máy chủ. Bộ thu cần đang chạy; Telegram cần token/chat ID. Mô phỏng không gửi thông báo.";
  }catch(error){if(request===monitorSaveRequest&&data?.source==="ssi")$("monitor-feedback").textContent=
    (error.name==="AbortError" ? "Chưa xác nhận được kết quả lưu. Hãy tải lại danh mục đã lưu trước khi thử lại." : error.message)+" Danh mục đang nhập vẫn được giữ lại.";}
  finally{clearTimeout(timeout);if(request===monitorSaveRequest)button.disabled=Boolean(data?.cloud)||data?.source!=="ssi";}
}

async function loadStockReport(event){
  event?.preventDefault();if(!data?.monitor||data.cloud)return;
  const version=++reportVersion;const source=data.source;const day=data.day;
  const symbol=$("report-symbol").value.trim().toUpperCase();
  const isCurrent=()=>version===reportVersion&&data.source===source&&data.day===day&&$("report-symbol").value.trim().toUpperCase()===symbol;
  if(!data.monitor.catalog.some(r=>r.symbol===symbol)){$("stock-report-content").textContent="Mã không có trong danh mục cổ phiếu SSI đã lưu.";return;}
  reportBusy=true;$("report-load").disabled=true;$("stock-report-content").textContent="Đang lập báo cáo từ kho SSI…";
  try{
    const response=await fetch("/api/stock-report?"+new URLSearchParams({symbol,source,day:day||""}));
    if(!response.ok)throw new Error();const report=await response.json();
    if(!isCurrent())return;
    const target=$("stock-report-content");target.replaceChildren(element("h3",symbol+" · "+(source==="demo"?"Mô phỏng": "SSI")+" · "+(day?dayLabel(day):"Chưa có phiên")));
    if(report.current){const r=report.current;target.append(element("p","Cửa sổ "+r.minutes+" phút kết thúc "+r.slot+": áp lực ước lượng "+money(r.pressure)+
      " ("+percent.format(r.pressure_ratio)+" GTGD), giá "+percent.format(r.price_return)+". Phân loại được "+monitorCoverage.format(r.coverage)+" giá trị giao dịch."));}
    else target.append(element("p","Chưa có cửa sổ giao dịch đủ điều kiện. Không suy diễn áp lực mua/bán từ dữ liệu cuối ngày."));
    const table=element("table",undefined,"ranking");const head=table.createTHead().insertRow();["Nhóm chỉ số","Cách giải thích thay đổi"].forEach(x=>head.append(element("th",x)));
    for(const item of report.indicator_changes){const tr=table.insertRow();tr.append(element("th",item.indicator),element("td",item.driver));}
    target.append(table,element("h3","Đối chiếu dữ liệu cơ bản"),element("p",report.assessment));
    if(report.context_note)target.append(element("p",report.context_note));
    for(const observation of report.fundamentals?.observations||[]){
      const facts=element("dl",undefined,"event-facts");
      for(const [key,value] of Object.entries(observation.values)){const item=element("div");item.append(element("dt",key),element("dd",count.format(value)));facts.append(item);}
      target.append(element("h3","Kỳ SSI "+observation.year+" / "+observation.period),facts);
    }
    if(report.fundamentals?.observations.length)target.append(element("p",report.fundamentals.note));
    for(const change of report.fundamentals?.changes||[]){
      target.append(element("p",change.indicator+" · kỳ "+change.period+" năm "+change.year+": "+count.format(change.current)+
        " so với "+count.format(change.previous)+" cùng kỳ năm trước; chênh lệch giá trị gốc "+count.format(change.delta)+". "+change.driver+"."));
    }
    if(report.context.length){
      target.append(element("p","Dữ liệu tài chính SSI trả về để đối chiếu. Giữ nguyên số liệu và ngày kỳ báo cáo để đối chiếu."));
      for(const item of report.context){const details=element("details");details.append(element("summary",item.tool+" · lấy lúc "+observed(item.fetched_at)),element("pre",JSON.stringify(item.payload,null,2).slice(0,32000)));target.append(details);}
    }else target.append(element("p","Chưa có BCTC SSI MCP đã lưu cho mã này. Chỉ báo giao dịch không đủ để kết luận doanh nghiệp tốt hay xấu."));
  }catch{if(isCurrent())$("stock-report-content").textContent="Chưa lập được báo cáo. Hãy thử lại; không có nhận định thay thế bằng dữ liệu đoán.";}
  finally{if(version===reportVersion){reportBusy=false;$("report-load").disabled=Boolean(data.cloud)||contextBusy;}}
}

function initMonitorUI(){
  $("monitor-form").addEventListener("submit",saveMonitor);
  $("monitor-reload").addEventListener("click",async()=>{
    monitorDirty=false;monitorRevision=-1;await refresh(true);
    $("monitor-feedback").textContent="Đã tải danh mục máy chủ; bản nhập chưa lưu được thay bằng cấu hình đã lưu.";
  });
  $("monitor-form").addEventListener("input",()=>{monitorDirty=true;monitorEditVersion++;});
  $("monitor-search").addEventListener("input",renderMarketMonitor);
  $("stock-report-form").addEventListener("submit",loadStockReport);
  for(const id of ["report-symbol"])$(id).addEventListener("input",()=>clearStockReport("Lựa chọn báo cáo đã đổi. Hãy bấm Lập báo cáo để xem dữ liệu tương ứng."));
  $("report-enrich").addEventListener("click",async()=>{
    if(!data||data.source!=="ssi"||data.cloud)return;
    const symbol=$("report-symbol").value.trim().toUpperCase();const button=$("report-enrich");
    const version=++contextRequest;const key=monitorReportKey;
    const isCurrent=()=>version===contextRequest&&monitorReportKey===key&&data.source==="ssi"&&$("report-symbol").value.trim().toUpperCase()===symbol;
    contextBusy=true;button.disabled=true;$("report-load").disabled=true;
    $("stock-report-content").textContent="Đang kiểm tra kết nối SSI MCP…";
    try{
      const response=await fetch("/api/ssi-context",{method:"POST",headers:{"Content-Type":"application/json","X-Radar-Token":data.csrf_token},body:JSON.stringify({symbol})});
      const result=await response.json();if(!response.ok)throw new Error();
      if(!isCurrent())return;
      if(result.status==="updated"){await loadStockReport();}
      else{const p=element("p",result.message||"Chưa có quyền truy cập dữ liệu bổ sung SSI MCP.");const a=element("a","Hướng dẫn đăng nhập SSI MCP");a.href="https://mcp.ssi.com.vn/docs/en/ket-noi/";a.target="_blank";a.rel="noopener noreferrer";$("stock-report-content").replaceChildren(p,a);}
    }catch{if(isCurrent())$("stock-report-content").textContent="Không đọc được SSI MCP. Hãy kiểm tra quyền truy cập BCTC rồi thử lại.";}
    finally{if(version===contextRequest){contextBusy=false;button.disabled=data.source!=="ssi"||Boolean(data.cloud);$("report-load").disabled=reportBusy||Boolean(data.cloud);}}
  });
}
