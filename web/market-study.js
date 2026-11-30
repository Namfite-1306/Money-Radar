"use strict";
let marketStudyRequest = 0, marketStudyKey = "", marketStudyAt = 0;
let readinessRequest = 0, readinessKey = "", readinessAt = 0;
const marketOutcomePercent = new Intl.NumberFormat("vi-VN", {style:"percent",maximumFractionDigits:2,signDisplay:"exceptZero"});
const marketHitPercent = new Intl.NumberFormat("vi-VN", {style:"percent",maximumFractionDigits:1});
const marketStatusNames = {pending:"Chờ đến hạn",price_conflict:"Giá SSI chưa đối chiếu",missing_price:"Thiếu giá",calendar_unknown:"Chưa rõ lịch phiên",calendar_changed:"Lịch vừa thay đổi",not_applicable:"Không áp dụng",unevaluated:"Chờ đánh giá"};

function marketConfidenceText(result) {
  const intervals = [];
  for (const [key,label] of [["15m","15 phút"],["close","Cuối phiên"],["t3","T+3"]]) {
    const stat = result.horizons?.[key]?.raw, ci = stat?.ci;
    if (stat?.days>=5 && Array.isArray(ci) && ci.length===2 && ci.every(Number.isFinite) && ci[0]<=ci[1])
      intervals.push(label+": "+marketOutcomePercent.format(ci[0])+" đến "+marketOutcomePercent.format(ci[1])+" ("+stat.days+" phiên)");
  }
  return intervals.length ? "Khoảng tin cậy 95% của phản ứng giá theo chiều tín hiệu · "+intervals.join(" · ") :
    "Chưa đủ kết quả từ 5 phiên để hiển thị khoảng tin cậy. Cỡ mẫu nhỏ chưa đủ để kết luận hiệu quả.";
}

async function loadMarketStudy(force = false) {
  if (!data) return;
  const source = data.source, selectedDay = data.day;
  const scopeKey = data.scope?.key || "ALL", unit = $("market-study-unit").value, onlyDay = $("market-study-current").checked;
  const key = JSON.stringify([source,selectedDay,scopeKey,unit,onlyDay,Boolean(data.cloud)]);
  if (!force && marketStudyKey === key && Date.now()-marketStudyAt < 30000) return;
  const request = ++marketStudyRequest;
  const note = $("market-study-note"), body = $("market-study-results"), button = $("market-study-refresh");
  marketStudyKey = "";body.replaceChildren();$("market-study-episodes").replaceChildren();$("market-dossier").hidden=true;dossierRequest++;button.disabled = true;
  $("market-study-confidence").textContent="Chưa có khoảng tin cậy cho lựa chọn đang tải.";
  if (data.cloud) {
    note.textContent = "Hồ sơ thị trường mới chưa được xuất bản lên cloud. Xem kết quả trên máy bộ thu.";
    $("market-study-limit").textContent = "Không dùng số liệu khối ngoại thay thế cho kết quả áp lực toàn thị trường.";
    $("market-study-confidence").textContent="Chưa có dữ liệu kiểm chứng thị trường trên bản cloud.";
    button.disabled = false;return;
  }
  note.textContent = "Đang đọc hồ sơ và kết quả đã lưu…";
  const controller = new AbortController(), timeout = setTimeout(()=>controller.abort(),12000);
  try {
    const query = new URLSearchParams({source,scope:scopeKey,unit});
    if (selectedDay && onlyDay) query.set("day",selectedDay);
    const response = await fetch("/api/market-evaluation?"+query,{signal:controller.signal});
    if (!response.ok) throw new Error();
    const result = await response.json();
    if (request !== marketStudyRequest || data.source !== source || data.day !== selectedDay || (data.scope?.key || "ALL") !== scopeKey) return;
    if (result.source !== source) throw new Error();
    const scope = data.scope?.label || "Cả 3 sàn";
    note.textContent = (source === "demo" ? "MÔ PHỎNG · cùng bộ dữ liệu với màn hình theo dõi · " : "SSI đã lưu · ")+
      scope+" · "+(onlyDay ? dayLabel(result.day || selectedDay) : "Tất cả phiên đã lưu")+
      " · "+result.windows+" cửa sổ / "+result.episodes+" đợt / "+result.notifications+" thông báo đã gửi · Mẫu: "+(unit==="episode"?"cửa sổ đầu mỗi đợt":"từng cửa sổ, có chồng lấn");
    for (const [key,label] of [["15m","Sau 15 phút"],["close","Cuối phiên"],["t3","T+3"]]) {
      const values = result.horizons?.[key] || {}, raw = values.raw, excess = values.excess;
      const row = element("tr"), heading = element("th",label);heading.scope = "row";
      const missing = Object.entries(values.statuses || {}).filter(([status])=>status !== "ready").map(([status,n])=>(marketStatusNames[status] || status)+": "+n).join(" · ");
      row.append(heading,element("td",String(raw?.n ?? 0),"number"),
        element("td",raw ? marketOutcomePercent.format(raw.mean) : "—","number"),
        element("td",excess ? marketOutcomePercent.format(excess.mean)+" (n="+excess.n+")" : "—","number"),
        element("td",raw ? marketHitPercent.format(raw.hit_rate) : "—","number"),element("td",missing || (result.events ? "Đủ giá" : "Chưa có cảnh báo")));
      body.append(row);
    }
    $("market-study-limit").textContent = (source === "demo" ? "Số liệu mô phỏng chỉ kiểm tra cách xử lý; không đo hiệu quả đầu tư. " : "")+
      (result.events ? result.note : "Chưa có hồ sơ áp lực thị trường. Bộ thu cần chạy trong phiên; dữ liệu cuối ngày không tái dựng được tick rule.")+
      " Khoảng tin cậy cần ít nhất 5 ngày có kết quả.";
    $("market-study-confidence").textContent=marketConfidenceText(result);
    const list = $("market-study-episodes");
    for(const episode of result.recent || []) {
      const button=element("button",episode.symbol+" · "+dayLabel(episode.day)+" · "+episode.start+"–"+episode.end+" · "+episode.windows+" cửa sổ", "action-button");
      button.type="button";button.addEventListener("click",()=>loadMarketDossier(episode.id));list.append(button);
    }
    if(!result.recent?.length)list.append(element("p","Chưa có đợt sự kiện trong phạm vi đang chọn."));
    marketStudyKey = key;marketStudyAt = Date.now();
  } catch (error) {
    if (request === marketStudyRequest) {
      body.replaceChildren();note.textContent = "Chưa tải được kiểm chứng thị trường. Kiểm tra máy chủ rồi chọn Tải lại kết quả.";
      $("market-study-limit").textContent = "Kết quả trước đã được ẩn để tránh dùng nhầm nguồn hoặc phiên.";
      $("market-study-confidence").textContent="Chưa hiển thị khoảng tin cậy vì kết quả chưa tải được.";
    }
  } finally {
    clearTimeout(timeout);if (request === marketStudyRequest) button.disabled = false;
  }
}

async function loadReadiness(force = false) {
  if (!data) return;
  const source = data.source, revision = data.monitor?.preferences?.revision;
  const key = JSON.stringify([source,revision,Boolean(data.cloud)]);
  if (!force && key === readinessKey && Date.now()-readinessAt < 20000) return;
  const request = ++readinessRequest;
  const summary = $("readiness-summary"), list = $("readiness-checks");
  if (data.cloud) {summary.textContent = "Bản cloud hiển thị dữ liệu đã xuất bản. Kiểm tra cấu hình và bộ thu tại máy chủ cục bộ.";list.replaceChildren();return;}
  const controller = new AbortController(), timeout = setTimeout(()=>controller.abort(),7000);
  try {
    const response = await fetch("/api/readiness?mode="+(source === "demo" ? "demo" : "live"),{signal:controller.signal});
    if (!response.ok) throw new Error();
    const result = await response.json();
    if (request !== readinessRequest || data.source !== source) return;
    const labels = {outside_hours:"Ngoài giờ giao dịch",lunch_break:"Giờ nghỉ trưa",stale:"Bộ thu chưa cập nhật",waiting:"Chưa có trạng thái bộ thu",receiving:"Bộ thu đang nhận bản tin",connected:"Đã kết nối, đang chờ bản tin",auth_error:"SSI từ chối xác thực",retrying:"Đang thử kết nối lại",clock_error:"Cần kiểm tra giờ hệ thống",connecting:"Đang kết nối",stopped:"Bộ thu đã dừng"};
    summary.textContent = source === "demo" ? "Đang mô phỏng · không kết nối SSI và không gửi thông báo. Có thể dùng ngay để trình diễn." :
      (labels[result.operation] || "Chưa xác định trạng thái")+" · "+(result.configuration_ready ? "Cấu hình offline đạt." : "Cấu hình cần bổ sung.")+
      " "+(result.notifications_configured ? "Danh mục và cấu hình Telegram đã bật; chưa xác minh gửi." : "Thông báo danh mục chưa đủ cấu hình hoặc chưa bật.");
    const status = {pass:"Đạt",warn:"Cần chú ý",fail:"Cần sửa",info:"Thông tin"};
    list.replaceChildren(...result.checks.map(check=>element("li",status[check.status]+" · "+check.detail)));
    readinessKey = key;readinessAt = Date.now();
  } catch (error) {
    if (request === readinessRequest) {summary.textContent = "Chưa đọc được trạng thái vận hành. Kiểm tra máy chủ và tải lại trang.";list.replaceChildren();}
  } finally {clearTimeout(timeout);}
}

function initMarketStudy() {
  $("market-study-refresh").addEventListener("click",()=>loadMarketStudy(true));
  for (const id of ["market-study-unit","market-study-current"]) $(id).addEventListener("change",()=>loadMarketStudy(true));
  $("monitor-show-overview").addEventListener("click",()=>setView("overview"));
  $("monitor-show-demo").addEventListener("click",()=>{
    setView("evaluation");
    if (data?.source !== "demo") {$("source").value="demo";pinnedDay=null;refresh();}
  });
}

let dossierRequest = 0;
async function loadMarketDossier(id) {
  const request=++dossierRequest, source=data.source, scope=data.scope?.key, day=data.day;
  const section=$("market-dossier"), content=$("market-dossier-content");
  section.hidden=false;content.textContent="Đang đọc hồ sơ đã lưu…";
  const controller=new AbortController(), timeout=setTimeout(()=>controller.abort(),10000);
  try {
    const response=await fetch("/api/market-dossier?"+new URLSearchParams({id,source}),{signal:controller.signal});
    if(!response.ok)throw new Error();const result=await response.json();
    if(request!==dossierRequest || data.source!==source || data.day!==day || data.scope?.key!==scope)return;
    const e=result.evidence, w=e.window;
    content.replaceChildren(element("h4",result.symbol+" · "+result.board+" · "+dayLabel(result.day)+" · "+result.start+"–"+result.end));
    content.append(element("p",(source==="demo"?"MÔ PHỎNG. ":"SSI. ")+result.windows+" cửa sổ; lấy cửa sổ đầu làm mẫu. "+(result.retrospective?"Phát hiện hồi cứu. ":"Đã ghi nhận theo thời gian xử lý. ")+"Lưu lúc "+observed(result.detected_at)+"."));
    content.append(element("p","Áp lực "+money(w.pressure)+" · tỷ trọng "+marketOutcomePercent.format(w.pressure_ratio)+" · biến động giá "+marketOutcomePercent.format(w.price_return)+" · độ phủ "+marketHitPercent.format(w.coverage)));
    content.append(element("p","Ngưỡng đã đóng băng: "+money(e.thresholds.min_net)+" · tỷ trọng "+marketHitPercent.format(e.thresholds.min_ratio)+" · độ phủ "+marketHitPercent.format(e.thresholds.min_coverage)+". Phiên bản "+result.version));
    for(const row of result.outcomes)content.append(element("p",({"15m":"15 phút",close:"Cuối phiên",t3:"T+3"}[row.horizon])+": "+(row.status==="ready"?marketOutcomePercent.format(row.directed_return):marketStatusNames[row.status]||row.status)+" · đối chứng: "+row.controls+" · đánh giá lúc "+observed(row.evaluated_at)));
    content.append(element("p","Giá chưa điều chỉnh / chưa trừ phí. Lịch sử thay thế kết quả: "+result.revisions+" bản ghi."));
    for(const flag of result.quality||[])content.append(element("p","Chất lượng dữ liệu · "+flag.day+" · "+(flag.kind==="close_conflict"?"Giá đóng cửa SSI khác giá nến cuối; chưa dùng cho đánh giá cuối phiên/T+3.":"Khác biệt trường dữ liệu SSI cần đối chiếu định nghĩa.")));
    section.scrollIntoView({block:"nearest"});
  } catch {if(request===dossierRequest)content.textContent="Chưa tải được hồ sơ. Chọn lại đợt sự kiện để thử lại.";}
  finally {clearTimeout(timeout);}
}
