"use strict";

const EV_STATES = {new: "Chưa rà soát", reviewing: "Đang rà soát", verified: "Đã kiểm chứng", dismissed: "Đã loại"};
const EV_TRIGGERS = {rule: "Ngoài ngưỡng lịch sử", strong: "Dòng tiền mạnh", ai: "AI bất thường"};
let activeEventId = null, eventPage = 0, reviewBase = null, reviewDirty = false, reviewSaving = false;
const eventPageSize = 20;
const eventDrafts = new Map();

function eventDataset() { return preview || data; }
function prepareEventRows() {
  return filterWatchlist(eventDataset()?.rows || [], $("watchlist-filter").value === "custom");
}
function eventCandidates() {
  const dataset = eventDataset();
  const watch = $("watchlist-filter").value === "custom" ? new Set(getWatchlist()) : null;
  return (dataset?.events || []).filter(event => (!timer || event.slot <= activeSlot) && (!watch || watch.has(event.symbol)));
}

function renderPipeline() {
  const p = data.pipeline;
  if (!p) return;
  $("pipeline-context").textContent = data.source === "demo"
    ? "Môi trường mô phỏng · Kết luận được lưu riêng với sự kiện SSI."
    : "SSI → SQLite → Cửa sổ hợp lệ → Hồ sơ sự kiện → Kiểm chứng";
  const events = data.events || [];
  const states = events.reduce((acc, event) => { acc[event.review.state] = (acc[event.review.state] || 0) + 1; return acc; }, {});
  $("pipeline-steps").replaceChildren(...[
    ["Cửa sổ hợp lệ", count.format(p.windows), "Từ " + count.format(p.intraday_symbols) + " mã trong phiên"],
    ["Sự kiện phát hiện", count.format(events.length), "Ngưỡng lịch sử, dòng tiền mạnh hoặc AI"],
    ["Đang rà soát", count.format(states.reviewing || 0), "Có ghi chú và lịch sử thay đổi"],
    ["Đã kết luận", count.format((states.verified || 0) + (states.dismissed || 0)), "Kiểm chứng " + (states.verified || 0) + " · Loại " + (states.dismissed || 0)],
  ].map(([label, value, note]) => {
    const li = element("li"); li.append(element("span", label), element("strong", value), element("small", note)); return li;
  }));
  const feed = p.feed ? observed(p.feed.at) : "Chưa có bản tin trạng thái";
  const lines = [
    "Danh mục SSI đã lưu: " + Object.entries(p.catalog || {}).map(([board, n]) => board + " " + count.format(n)).join(" · "),
    "Bản ghi cuối ngày mới nhất: " + (p.latest_daily ? dayLabel(p.latest_daily) : "Chưa có") + " · Bộ thu ghi trạng thái lúc " + feed,
    "Bộ phát hiện nền: " + (p.processor ? "lần chạy gần nhất " + observed(p.processor.at) : "chưa ghi nhận lần chạy") +
      ". Bộ thu khi chạy sẽ cập nhật hồ sơ mỗi 45 giây; dashboard cũng cập nhật khi tải dữ liệu.",
    "Máy chủ chỉ mở ở 127.0.0.1. Kiểm tra Host và Origin; thao tác lưu cần token cùng nguồn và có nhật ký SQLite.",
    "API key và secret nằm ở máy chủ. Không có chức năng đặt lệnh. Đây là ứng dụng cục bộ cho một người dùng; chưa có tài khoản và phân quyền nhiều người.",
  ];
  $("operations-detail").replaceChildren(...lines.map(text => element("p", text)));
}

function renderEvents() {
  const dataset = eventDataset();
  if (!dataset) return;
  const search = $("event-search").value.trim().toUpperCase();
  const state = $("event-state").value, trigger = $("event-trigger").value;
  const all = eventCandidates();
  const filtered = all.filter(event => event.symbol.includes(search) &&
    (state === "all" || event.review.state === state) && (trigger === "all" || event.triggers.includes(trigger)));
  const pages = Math.max(1, Math.ceil(filtered.length / eventPageSize));
  eventPage = Math.max(0, Math.min(eventPage, pages - 1));
  $("events-context").textContent = (dataset.source === "demo" ? "Mô phỏng" : "SSI đã lưu") + " · " + dataset.scope.label +
    (dataset.day ? " · " + dayLabel(dataset.day) : "") + " · Sự kiện từ cửa sổ 15 phút. AI ≥ 0,65 là bộ lọc khảo sát, không phải xác suất tăng giá.";
  $("event-count").textContent = count.format(filtered.length) + " / " + count.format(all.length) + " sự kiện";
  if (!filtered.some(event => event.id === activeEventId)) {
    activeEventId = filtered[eventPage * eventPageSize]?.id || null;
    reviewBase = null; reviewDirty = false;
  }
  $("event-pagination").hidden = filtered.length <= eventPageSize;
  $("event-page").textContent = "Trang " + (eventPage + 1) + "/" + pages;
  $("event-prev").disabled = !eventPage;
  $("event-next").disabled = eventPage + 1 >= pages;
  const visible = filtered.slice(eventPage * eventPageSize, (eventPage + 1) * eventPageSize);
  $("event-list").replaceChildren(...visible.map(event => {
    const button = element("button", undefined, "event-item");
    button.type = "button"; button.setAttribute("aria-pressed", String(event.id === activeEventId));
    const heading = element("span", undefined, "event-item-heading");
    heading.append(element("strong", event.symbol), element("span", event.slot + " · " + event.board));
    const values = element("span", undefined, "event-item-values");
    values.append(element("span", money(event.evidence.net), direction(event.evidence.net)),
      element("span", percent.format(event.evidence.ratio) + " GTGD"));
    button.append(heading, values, element("span", EV_STATES[event.review.state] +
      (event.review.evidence_changed ? " · Cần xem lại bằng chứng" : ""), "event-item-state"));
    button.addEventListener("click", () => { activeEventId = event.id; reviewBase = null; reviewDirty = false; renderEvents();
      if (innerWidth <= 1100) $("event-title").focus(); });
    return button;
  }));
  if (!filtered.length) {
    const box = element("div", undefined, "event-list-empty");
    box.append(element("h3", all.length ? "Không có sự kiện khớp bộ lọc" : "Chưa có sự kiện đủ điều kiện"),
      element("p", all.length ? "Thử bỏ mã tìm kiếm hoặc đổi trạng thái rà soát."
        : "Cần cửa sổ nội phiên hợp lệ và điều kiện phát hiện. Không có cảnh báo không đồng nghĩa với không có dữ liệu."));
    const button = element("button", all.length ? "Xóa bộ lọc" : "Mở theo dõi phiên", "action-button");
    button.type = "button"; button.addEventListener("click", () => {
      if (!all.length) { setView("session"); return; }
      $("event-search").value = ""; $("event-state").value = "all"; $("event-trigger").value = "all"; renderEvents();
    });
    box.append(button); $("event-list").append(box);
  }
  const event = filtered.find(event => event.id === activeEventId);
  $("event-dossier").hidden = !event;
  if (event) renderEventDossier(event);
}

function eventSection(title) {
  const section = element("section", undefined, "evidence-section");
  section.append(element("h3", title)); return section;
}

function renderEventDossier(event) {
  const e = event.evidence;
  $("event-title").textContent = event.symbol + " · " + (e.net > 0 ? "Mua ròng" : "Bán ròng") + " bất thường";
  $("event-subtitle").textContent = dayLabel(event.day) + " · " + event.slot + " · " + event.board +
    " · " + (event.source === "demo" ? "Mô phỏng" : "SSI FastConnect") + " · " + event.version;
  const what = eventSection("Điều gì đã xảy ra?");
  const facts = element("dl", undefined, "event-facts");
  for (const [label, value] of [["Mua ngoại", money(e.buy)], ["Bán ngoại", money(e.sell)],
    ["Mua bán ròng", money(e.net)], ["Giá trị khớp lệnh", money(e.value)], ["Tỷ trọng ròng", percent.format(e.ratio)]]) {
    const item = element("div"); item.append(element("dt", label), element("dd", value)); facts.append(item);
  }
  what.append(facts);
  const why = eventSection("Vì sao được phát hiện?");
  const reasons = element("ul");
  if (event.triggers.includes("rule")) reasons.append(element("li", "Tỷ trọng " + percent.format(e.ratio) +
    " ngoài khoảng P5–P95: " + percent.format(e.low) + " đến " + percent.format(e.high) +
    " của " + e.history + " phiên trước, cùng mã và giờ."));
  if (event.triggers.includes("strong")) reasons.append(element("li", "Đạt đồng thời |ròng| ≥ 1 tỷ đồng và |tỷ trọng| ≥ 20%."));
  if (event.triggers.includes("ai")) reasons.append(element("li", "Isolation Forest: " + e.ai.toFixed(3) +
    " / ngưỡng sàng lọc 0,65. Mô hình dùng tỷ trọng, thanh khoản tương đối, biến động giá và chuỗi cùng chiều."));
  if (e.history < 20) reasons.append(element("li", "Chưa đủ 20 phiên cùng mã và giờ để kiểm tra ngưỡng lịch sử."));
  why.append(reasons, element("p", "Điểm AI đo độ khác thường; không đo khả năng có lãi.", "evidence-note"));
  const context = eventSection("Giá phản ứng thế nào, có nhiễu không?");
  context.append(element("p", (e.reaction || "Chưa rõ phản ứng giá") + " · " + outcomePercent.format(e.price_return) + " trong cửa sổ."));
  context.append(element("p", e.net > 0 && e.price_return <= .002
    ? "Mua ròng chưa đi cùng mức tăng giá rõ rệt. Cần kiểm tra cung đối ứng, thanh khoản và diễn biến kế tiếp."
    : e.net < 0 && e.price_return >= -.002 ? "Bán ròng chưa đi cùng mức giảm giá rõ rệt. Cần kiểm tra cầu đối ứng và diễn biến kế tiếp."
    : "Giá và dòng tiền đang cùng chiều trong cửa sổ; quan sát này chưa chứng minh quan hệ nhân quả."));
  for (const etf of e.etf || []) {
    const p = element("p", "Lịch ETF được nhập: "); const link = element("a", etf.name);
    link.href = etf.source; link.target = "_blank"; link.rel = "noopener noreferrer"; p.append(link); context.append(p);
  }
  context.append(element("p", e.deal ? "Thỏa thuận lớn trong ngày: " + money(e.deal) +
    ". Nhãn theo ngày có thể chỉ biết sau thời điểm cảnh báo." : "Chưa có nhãn thỏa thuận lớn trong dữ liệu đã lưu; lịch ETF nhập tay có thể chưa đầy đủ."));
  context.append(element("p", "SSI không xác định tổ chức đứng sau từng giao dịch. Danh mục quỹ công bố không phải bằng chứng quỹ đã mua/bán trong cửa sổ này.", "evidence-note"));
  const result = eventSection("Sau sự kiện, kết quả ra sao?");
  const table = element("table", undefined, "event-outcomes");
  const header = table.createTHead().insertRow();
  ["Mốc", "Giá sau sự kiện", "Đối chứng", "Chênh lệch", "Mẫu"].forEach(text => header.append(element("th", text)));
  const body = table.createTBody();
  for (const [key, label] of horizons) {
    const outcome = event.outcomes[key]; const tr = body.insertRow();
    const available = !timer;
    const th = element("th", label); th.scope = "row";
    tr.append(th, element("td", available ? returnLabel(outcome.value) : "Ẩn khi phát lại"),
      element("td", returnLabel(outcome.control)), element("td", available ? returnLabel(outcome.excess) : "—"),
      element("td", String(outcome.n)));
  }
  const scroll = element("div", undefined, "scroll-region"); scroll.append(table); result.append(scroll);
  result.append(element("p", "Đối chứng: cùng mã và giờ ở các phiên trước, không vượt ngưỡng lịch sử hoặc ngưỡng mạnh; loại thêm bất thường AI nếu đã có điểm. Chỉ dùng kết quả đã có trước ngày phát hiện. Ô — là thiếu giá hoặc mẫu, không phải 0%.", "evidence-note"));
  result.append(element("p", "Biến động giá chưa điều chỉnh, chưa trừ phí. T+3 dựa trên ba phiên thị trường có trong kho; thiếu lịch phiên có thể làm lệch mốc.", "evidence-note"));
  const button = element("button", "Xem đồ thị " + event.symbol, "action-button"); button.type = "button";
  button.addEventListener("click", () => openSymbolModal(event.symbol)); result.append(button);
  $("event-evidence").replaceChildren(what, why, context, result);
  if (!reviewBase || reviewBase.id !== event.id) {
    const draft = eventDrafts.get(event.id);
    reviewBase = draft?.base || {id: event.id, revision: event.review.revision, fingerprint: event.fingerprint};
    $("review-state").value = draft?.state || event.review.state;
    $("review-note").value = draft?.note ?? event.review.note;
    $("review-feedback").textContent = draft ? "Đã khôi phục bản nháp chưa lưu trong phiên duyệt này."
      : event.review.evidence_changed ? "Bằng chứng đã đổi sau lần rà soát trước. Hãy kiểm tra lại trước khi kết luận." : "";
    $("event-audit").open = false; $("event-audit-list").replaceChildren(); reviewDirty = Boolean(draft);
  } else if (reviewBase.fingerprint !== event.fingerprint || reviewBase.revision !== event.review.revision) {
    $("review-feedback").textContent = "Hồ sơ đã thay đổi. Tải lại bằng chứng trước khi lưu.";
  }
  for (const option of $("review-state").options) {
    option.disabled = ["verified", "dismissed"].includes(option.value) &&
      !["reviewing", option.value].includes(event.review.state);
  }
  $("review-save").disabled = reviewSaving || Boolean(timer);
}

function openEvent(identity) {
  stop(); activeEventId = identity; reviewBase = null; reviewDirty = false;
  $("event-search").value = ""; $("event-state").value = "all"; $("event-trigger").value = "all";
  const index = eventCandidates().findIndex(event => event.id === identity);
  eventPage = Math.max(0, Math.floor(index / eventPageSize));
  setView("events"); $("event-title").focus({preventScroll: true});
}

async function saveEventReview(event) {
  event.preventDefault(); if (!reviewBase || reviewSaving || timer) return;
  const selected = eventCandidates().find(item => item.id === reviewBase.id); if (!selected) return;
  const state = $("review-state").value, note = $("review-note").value;
  if (["verified", "dismissed"].includes(state) && !note.trim()) {
    $("review-feedback").textContent = "Ghi lý do trước khi xác nhận hoặc loại sự kiện."; $("review-note").focus(); return;
  }
  const base = {...reviewBase};
  reviewSaving = true; $("review-save").disabled = true; $("review-feedback").textContent = "Đang lưu…";
  try {
    const response = await fetch("/api/event-review", {method: "POST", headers: {
      "Content-Type": "application/json", "X-Radar-Token": eventDataset().csrf_token},
      body: JSON.stringify({...base, state, note})});
    const result = await response.json();
    if (!response.ok) throw new Error(result.error || "Chưa lưu được.");
    selected.review = result;
    eventDrafts.delete(base.id);
    if (activeEventId !== base.id) return;
    reviewBase = null; reviewDirty = false; renderEvents(); renderPipeline();
    $("review-feedback").textContent = "Đã lưu " + selected.symbol + " " + selected.slot + " · Phiên bản " + result.revision +
      (activeEventId !== base.id ? ". Đang mở hồ sơ kế tiếp theo bộ lọc." : ".");
  } catch (error) {
    if (activeEventId === base.id) $("review-feedback").textContent = error.message + " Ghi chú vẫn được giữ trên màn hình.";
  } finally { reviewSaving = false; $("review-save").disabled = false; }
}

function initEventsUI() {
  const rememberDraft = () => {
    reviewDirty = true;
    if (reviewBase) eventDrafts.set(activeEventId, {note: $("review-note").value,
      state: $("review-state").value, base: {...reviewBase}});
  };
  ["event-search", "event-state", "event-trigger"].forEach(id => $(id).addEventListener(id === "event-search" ? "input" : "change", () => {
    eventPage = 0; renderEvents();
  }));
  $("event-prev").addEventListener("click", () => { eventPage--; activeEventId = null; renderEvents(); });
  $("event-next").addEventListener("click", () => { eventPage++; activeEventId = null; renderEvents(); });
  $("event-review-form").addEventListener("submit", saveEventReview);
  $("review-reload").addEventListener("click", async () => {
    const identity = activeEventId, draft = $("review-note").value, dirty = reviewDirty;
    await refresh(true);
    if (activeEventId !== identity) return;
    eventDrafts.delete(identity);
    reviewBase = null; renderEvents();
    if (dirty) { $("review-note").value = draft; rememberDraft(); }
    $("review-feedback").textContent = "Đã tải lại bằng chứng. Ghi chú chưa lưu được giữ lại.";
  });
  $("review-note").addEventListener("input", rememberDraft);
  $("review-state").addEventListener("change", rememberDraft);
  $("overview-events").addEventListener("click", () => setView("events"));
  $("event-back").addEventListener("click", () => $("event-inbox-heading").scrollIntoView({block: "start"}));
  $("empty-overview").addEventListener("click", () => setView("overview"));
  $("empty-demo").addEventListener("click", () => { $("source").value = "demo"; pinnedDay = null; refresh(); });
  $("empty-retry").addEventListener("click", () => refresh());
  $("event-audit").addEventListener("toggle", async () => {
    if (!$("event-audit").open || !activeEventId) return;
    const identity = activeEventId; $("event-audit-list").textContent = "Đang tải…";
    try {
      const response = await fetch("/api/event-audit?" + new URLSearchParams({id: identity}));
      if (!response.ok) throw new Error(); const rows = await response.json();
      if (activeEventId !== identity) return;
      $("event-audit-list").replaceChildren(...rows.map(row => element("li", observed(row.at) + " · " +
        EV_STATES[row.old_state] + " → " + EV_STATES[row.new_state] + (row.note ? " · " + row.note : ""))));
      if (!rows.length) $("event-audit-list").append(element("li", "Chưa có thao tác rà soát."));
    } catch { if (activeEventId === identity) $("event-audit-list").textContent = "Chưa tải được lịch sử. Đóng và mở lại để thử."; }
  });
}
