"use strict";
let monitorRevision = -1, monitorDirty = false, reportVersion = 0;
let monitorReportKey = "", reportBusy = false, contextBusy = false, contextRequest = 0;
const monitorCoverage = new Intl.NumberFormat("vi-VN",{style:"percent",maximumFractionDigits:1});

function clearStockReport(message) {
  reportVersion++;contextRequest++;reportBusy=false;contextBusy=false;
  $("stock-report-content").textContent=message;
  $("report-load").disabled=Boolean(data?.cloud)||!data?.monitor;
  $("report-enrich").disabled=Boolean(data?.cloud)||data?.source!=="ssi";
}

function renderMarketMonitor() {
  const key=JSON.stringify([data?.source,data?.day,data?.scope?.key]);
  if(monitorReportKey && monitorReportKey!==key)clearStockReport("Bộ lọc đã thay đổi. Hãy lập lại báo cáo cho phiên và nguồn đang chọn.");
  monitorReportKey=key;
  const m=data?.monitor;if(!m){
    $("monitor-coverage").textContent="Máy chủ chưa xuất bản dữ liệu theo dõi toàn thị trường. Cần cập nhật và xuất bản lại từ bộ thu.";
    for(const id of ["monitor-save","report-enrich","report-load"])$(id).disabled=true;
    return;
  }
  $("monitor-definition").textContent=m.definition + " Cửa sổ thực: 5 phút, cập nhật theo mốc 1 phút; mô phỏng cũ dùng mốc 15 phút.";
  const prefs=m.preferences;
  if(!monitorDirty && monitorRevision!==prefs.revision){
    $("monitor-symbols").value=prefs.symbols.join(", ");
    $("monitor-net").value=prefs.min_net/1e9;$("monitor-ratio").value=prefs.min_ratio*100;
    $("monitor-enabled").checked=prefs.enabled;monitorRevision=prefs.revision;
  }
  const cloud=Boolean(data.cloud);
  $("monitor-save").disabled=cloud;$("report-enrich").disabled=cloud||data.source!=="ssi"||contextBusy;
  $("report-load").disabled=cloud||reportBusy||contextBusy;
  if(cloud)$("monitor-feedback").textContent="Bản cloud đọc dữ liệu đã xuất bản. Cấu hình cảnh báo và báo cáo bổ sung hiện thao tác trên máy bộ thu.";
  $("monitor-catalog").replaceChildren(...m.catalog.map(item=>new Option(item.symbol+" · "+item.board,item.symbol)));
  const search=$("monitor-search").value.trim().toUpperCase();
  const rows=m.stocks.filter(r=>r.symbol.includes(search)).sort((a,b)=>Number(prefs.symbols.includes(b.symbol))-Number(prefs.symbols.includes(a.symbol))||Math.abs(b.pressure)-Math.abs(a.pressure));
  $("monitor-coverage").textContent=(data.source==="demo"?"Mô phỏng · ":"SSI · ")+m.stocks.length+" mã có cửa sổ hợp lệ / "+m.catalog.length+" cổ phiếu trong danh mục. Đang hiển thị "+Math.min(rows.length,100)+" mã gần nhất phù hợp bộ lọc.";
  if(!rows.length){
    $("monitor-table").replaceChildren(element("p",m.stocks.length?"Không có mã khớp tìm kiếm.":
      "Chưa có chuỗi giao dịch liên tục cho phiên này. Bộ thu cần chạy trong phiên; dữ liệu cuối ngày không thay thế chuỗi nội phiên.","monitor-empty"));
  }else{
    const table=element("table",undefined,"ranking");const head=table.createTHead().insertRow();
    ["Mã / mốc", "Áp lực ước lượng", "Tỷ trọng", "Giá", "Phân loại GTGD", "Danh mục"].forEach(text=>head.append(element("th",text)));
    const body=table.createTBody();
    for(const r of rows.slice(0,100)){
      const tr=body.insertRow();const th=element("th");th.scope="row";
      const button=element("button",r.symbol+" · "+r.slot);button.type="button";
      button.addEventListener("click",()=>{$("report-symbol").value=r.symbol;loadStockReport();$("stock-report-heading").scrollIntoView();});th.append(button);
      tr.append(th,element("td",money(r.pressure),direction(r.pressure)),element("td",percent.format(r.pressure_ratio)),
        element("td",percent.format(r.price_return),direction(r.price_return)),element("td",monitorCoverage.format(r.coverage)),
        element("td",prefs.symbols.includes(r.symbol)?"Đang theo dõi":"—"));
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
  event.preventDefault();if(!data?.monitor||data.cloud)return;
  const button=$("monitor-save");button.disabled=true;$("monitor-feedback").textContent="Đang lưu…";
  try{
    const body={symbols:[...new Set($("monitor-symbols").value.toUpperCase().split(",").map(s=>s.trim()).filter(Boolean))],
      min_net:Number($("monitor-net").value)*1e9,min_ratio:Number($("monitor-ratio").value)/100,
      min_coverage:data.monitor.preferences.min_coverage,enabled:$("monitor-enabled").checked,revision:monitorRevision};
    const response=await fetch("/api/monitor-preferences",{method:"POST",headers:{"Content-Type":"application/json","X-Radar-Token":data.csrf_token},body:JSON.stringify(body)});
    const result=await response.json();if(!response.ok)throw new Error(result.error||"Không lưu được cấu hình.");
    data.monitor.preferences=result;monitorDirty=false;monitorRevision=-1;renderMarketMonitor();
    $("monitor-feedback").textContent="Đã lưu trên máy chủ. Bộ thu cần đang chạy; Telegram cần token/chat ID. Mô phỏng không gửi thông báo.";
  }catch(error){$("monitor-feedback").textContent=error.message+" Danh mục đang nhập vẫn được giữ lại.";}
  finally{button.disabled=false;}
}

async function loadStockReport(event){
  event?.preventDefault();if(!data?.monitor||data.cloud)return;
  const version=++reportVersion;const source=data.source;const day=data.day;
  const symbol=$("report-symbol").value.trim().toUpperCase();
  const explain=$("report-explain").checked;
  const isCurrent=()=>version===reportVersion&&data.source===source&&data.day===day&&$("report-symbol").value.trim().toUpperCase()===symbol;
  if(!data.monitor.catalog.some(r=>r.symbol===symbol)){$("stock-report-content").textContent="Mã không có trong danh mục cổ phiếu SSI đã lưu.";return;}
  reportBusy=true;$("report-load").disabled=true;$("stock-report-content").textContent="Đang lập báo cáo từ kho SSI…";
  try{
    const response=await fetch("/api/stock-report?"+new URLSearchParams({symbol,source,day:day||"",explain:explain?"1":"0"}));
    if(!response.ok)throw new Error();const report=await response.json();
    if(!isCurrent())return;
    const target=$("stock-report-content");target.replaceChildren(element("h3",symbol+" · "+(source==="demo"?"Mô phỏng": "SSI")+" · "+(day?dayLabel(day):"Chưa có phiên")));
    if(report.current){const r=report.current;target.append(element("p","Cửa sổ "+r.minutes+" phút kết thúc "+r.slot+": áp lực ước lượng "+money(r.pressure)+
      " ("+percent.format(r.pressure_ratio)+" GTGD), giá "+percent.format(r.price_return)+". Phân loại được "+monitorCoverage.format(r.coverage)+" giá trị giao dịch."));}
    else target.append(element("p","Chưa có cửa sổ giao dịch đủ điều kiện. Không suy diễn áp lực mua/bán từ dữ liệu cuối ngày."));
    const table=element("table",undefined,"ranking");const head=table.createTHead().insertRow();["Nhóm chỉ số","Cách giải thích thay đổi"].forEach(x=>head.append(element("th",x)));
    for(const item of report.indicator_changes){const tr=table.insertRow();tr.append(element("th",item.indicator),element("td",item.driver));}
    target.append(table,element("h3","Nhận định đầu tư cơ bản"),element("p",report.assessment));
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
    if(explain){
      target.append(element("h3","Nguyên nhân và mức xác nhận"),element("p",report.explanation.conclusion));
      for(const news of report.news||[]){
        const item=element("p",news.title+" · SSI · "+(news.published_at?observed(news.published_at):"Chưa rõ giờ công bố")+
          " · "+({before_event:"Trong 24h trước cửa sổ",after_event:"Sau cửa sổ: không dùng làm nguyên nhân tại thời điểm đó",older_context:"Bối cảnh cũ",unknown:"Chưa xác định quan hệ thời gian"}[news.timing]));
        if(news.url){const a=element("a"," Mở nguồn SSI cung cấp");a.href=news.url;a.target="_blank";a.rel="noopener noreferrer";item.append(a);}target.append(item);
      }
      const list=element("ul");for(const item of report.explanation.candidates)list.append(element("li",item+": chưa có bằng chứng xác nhận."));target.append(list,element("p",report.explanation.note));
    }
    if(report.context.length){
      target.append(element("p","Bằng chứng SSI trả về dưới đây chưa được chuẩn hóa thành kết luận nhân quả. Giữ nguyên số liệu và ngày kỳ báo cáo để đối chiếu."));
      for(const item of report.context){const details=element("details");details.append(element("summary",item.tool+" · lấy lúc "+observed(item.fetched_at)),element("pre",JSON.stringify(item.payload,null,2).slice(0,32000)));target.append(details);}
    }else target.append(element("p","Chưa có BCTC/tin/nhận định SSI MCP đã lưu cho mã này. Chỉ báo giao dịch không đủ để kết luận doanh nghiệp tốt hay xấu."));
  }catch{if(isCurrent())$("stock-report-content").textContent="Chưa lập được báo cáo. Hãy thử lại; không có nhận định thay thế bằng dữ liệu đoán.";}
  finally{if(version===reportVersion){reportBusy=false;$("report-load").disabled=Boolean(data.cloud)||contextBusy;}}
}

function initMonitorUI(){
  $("monitor-form").addEventListener("submit",saveMonitor);
  $("monitor-reload").addEventListener("click",async()=>{
    monitorDirty=false;monitorRevision=-1;await refresh(true);
    $("monitor-feedback").textContent="Đã tải danh mục máy chủ; bản nhập chưa lưu được thay bằng cấu hình đã lưu.";
  });
  $("monitor-form").addEventListener("input",()=>{monitorDirty=true;});
  $("monitor-search").addEventListener("input",renderMarketMonitor);
  $("stock-report-form").addEventListener("submit",loadStockReport);
  for(const id of ["report-symbol","report-explain"])$(id).addEventListener("input",()=>clearStockReport("Lựa chọn báo cáo đã đổi. Hãy bấm Lập báo cáo để xem dữ liệu tương ứng."));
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
    }catch{if(isCurrent())$("stock-report-content").textContent="Không đọc được SSI MCP. Chưa xác định nguyên nhân, không suy diễn thành không có tin.";}
    finally{if(version===contextRequest){contextBusy=false;button.disabled=data.source!=="ssi"||Boolean(data.cloud);$("report-load").disabled=reportBusy||Boolean(data.cloud);}}
  });
}
