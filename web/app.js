"use strict";

const $ = (id) => document.getElementById(id);
const amount = new Intl.NumberFormat("vi-VN", {maximumFractionDigits: 1, signDisplay: "exceptZero"});
const percent = new Intl.NumberFormat("vi-VN", {style: "percent", maximumFractionDigits: 1, signDisplay: "exceptZero"});
const outcomePercent = new Intl.NumberFormat("vi-VN", {style: "percent", minimumFractionDigits: 2,
  maximumFractionDigits: 2, signDisplay: "exceptZero"});
const count = new Intl.NumberFormat("vi-VN");
const money = (value) => amount.format(value / 1e9) + " tỷ ₫";
const heatLimit = .20;
const direction = (value) => value > 0 ? "positive" : value < 0 ? "negative" : "";
const dayLabel = (day) => day.split("-").reverse().join("/");
const observed = (stamp) => stamp ? dayLabel(stamp.slice(0, 10)) + " " + stamp.slice(11, 19) : "—";
let data, chartData, preview, slots, activeSlot, activeSymbol, timer, pinnedDay, requestVersion = 0;
let previewEnabled = false;
const heatPageSize = 40;
let heatPage = 0;
let liveScope = "ALL";
let heatMode = "foreign";
let currentView = "monitor";
const views = {
  monitor: ["Theo dõi dòng tiền cổ phiếu", "Dành cho nhà đầu tư cá nhân: theo dõi áp lực giao dịch, danh mục cảnh báo và báo cáo doanh nghiệp từ SSI."],
  overview: ["Tổng quan thị trường", "Chỉ số, dòng tiền ngoại và độ phủ dữ liệu trên ba sàn."],
  events: ["Sự kiện dòng tiền ngoại", "Phát hiện bất thường, đối chiếu bằng chứng và theo dõi kết quả."],
  session: ["Theo dõi phiên", "Quan sát dòng tiền theo mã, thời gian và phản ứng giá."],
  symbol: ["Chi tiết cổ phiếu", "Giá, dòng tiền và hồ sơ danh mục công bố trong cùng một nơi."],
  evaluation: ["Đánh giá cảnh báo", "Đối chiếu diễn biến sau cảnh báo với các cửa sổ tham chiếu."],
};

function setView(name) {
  if (!views[name]) return;
  currentView = name;
  for (const key of Object.keys(views)) $("view-" + key).hidden = key !== name;
  for (const button of $("dashboard-nav").querySelectorAll("button")) {
    if (button.dataset.view === name) button.setAttribute("aria-current", "page");
    else button.removeAttribute("aria-current");
  }
  $("view-title").textContent = views[name][0];
  $("view-description").textContent = views[name][1];
  if (name !== "session") stop();
  if (name === "events") renderEvents();
  if (name === "monitor") renderMarketMonitor();
  if (name === "evaluation") {cumulativeStudy();loadMarketStudy();}
  window.scrollTo({top: 0, left: 0, behavior: "instant"});
}

function dashboardOverview() {
  const daily = data.daily;
  const symbols = new Set(data.rows.map(row => row.symbol));
  $("data-heading").textContent = data.source === "demo" ? "Đang xem dữ liệu mô phỏng"
    : data.state === "stale" ? "Bộ thu chưa cập nhật" : "Dữ liệu SSI đã lưu";
  $("data-description").textContent = data.source === "demo"
    ? count.format(symbols.size) + " mã có chuỗi mô phỏng · " + data.scope.label
    : count.format(symbols.size) + " mã có dữ liệu nội phiên" +
      (daily ? " · " + count.format(daily.records) + " mã có bản ghi cuối ngày" : "") +
      (data.day ? " · Phiên " + dayLabel(data.day) : "");
  $("overview-demo").textContent = data.source === "demo" ? "Mở theo dõi phiên" : "Khám phá bằng mô phỏng";
  const rows = daily?.leaders || [];
  const target = $("overview-flow");
  if (!rows.length) {
    target.replaceChildren(element("p", data.source === "demo"
      ? "Mở Theo dõi phiên để khám phá bản đồ dòng tiền mô phỏng."
      : "Chưa có đủ giá trị mua và bán ngoại của phiên này. Chọn một phiên đã lưu khác.", "overview-empty"));
    return;
  }
  const max = Math.max(1, ...rows.map(row => Math.abs(row.net)));
  target.replaceChildren(...rows.slice(0, 8).map(row => {
    const item = element("div", undefined, "flow-row");
    const label = element("span", row.symbol, "flow-symbol");
    const track = element("div", undefined, "flow-track");
    const bar = element("span", undefined, "flow-bar " + (row.net < 0 ? "sell" : "buy"));
    bar.style.width = Math.abs(row.net) / max * 48 + "%";
    track.append(bar);
    item.append(label, track, element("span", money(row.net), "flow-value " + direction(row.net)));
    return item;
  }));
}

const DEFAULT_WATCHLIST = ["HPG", "SSI", "FPT", "MWG", "VHM", "VCB", "MBB", "TCB", "VIC", "DGC", "VND", "VCI"];

function getWatchlist() {
  try {
    const raw = localStorage.getItem("radar_watchlist");
    if (raw) {
      const parsed = JSON.parse(raw);
      if (Array.isArray(parsed) && parsed.length) return parsed;
    }
  } catch {}
  return DEFAULT_WATCHLIST;
}

function setWatchlist(list) {
  try {
    localStorage.setItem("radar_watchlist", JSON.stringify(list));
  } catch {}
}

function filterWatchlist(rows, isCustom) {
  if (!isCustom) return rows;
  const wl = new Set(getWatchlist());
  return rows.filter(r => wl.has(r.symbol));
}

function aggregateRows(baseRows, step) {
  if (step <= 1) return baseRows;
  const slotMaps = new Map();
  for (const board of new Set(baseRows.map(row => row.board))) {
    const map = new Map();
    for (const [opening, closing] of [[board === "HOSE" ? 555 : 540, 690], [780, board === "UPCOM" ? 900 : 870]]) {
      for (let start = opening; start < closing; start += step * 15) {
        const end = Math.min(start + step * 15, closing);
        if (end - start < step * 15) continue;
        const target = String(Math.floor(end / 60)).padStart(2, "0") + ":" + String(end % 60).padStart(2, "0");
        for (let minute = start + 15; minute <= end; minute += 15) {
          map.set(String(Math.floor(minute / 60)).padStart(2, "0") + ":" + String(minute % 60).padStart(2, "0"),
            {target, count: (end - start) / 15});
        }
      }
    }
    slotMaps.set(board, map);
  }
  const groups = new Map();
  for (const r of baseRows) {
    const bucket = slotMaps.get(r.board)?.get(r.slot);
    if (!bucket) continue;
    const target = bucket.target;
    const key = r.board + ":" + r.symbol + "@" + target + ":" + r.segment;
    let acc = groups.get(key);
    if (!acc) {
      acc = {
        ...r,
        slot: target,
        buy: 0,
        sell: 0,
        net: 0,
        value: 0,
        whale_val: 0, buy_active: 0, sell_active: 0, delta: 0,
        _count: 0, _expected: bucket.count,
        _firstPrice: (r.price_return != null && r.price_return !== -1) ? r.price / (1 + r.price_return) : r.price,
        _lastPrice: r.price,
      };
      groups.set(key, acc);
    }
    acc.buy += r.buy;
    acc._count++;
    acc.sell += r.sell;
    acc.net += r.net;
    acc.value += r.value;
    acc.whale_val = (acc.whale_val || 0) + (r.whale_val || 0);
    acc.buy_active = (acc.buy_active || 0) + (r.buy_active || 0);
    acc.sell_active = (acc.sell_active || 0) + (r.sell_active || 0);
    acc.delta = (acc.delta || 0) + (r.delta || 0);
    acc.cum_delta = r.cum_delta ?? acc.delta;
    acc.cum_whale = r.cum_whale ?? acc.whale_val;
    acc.obi = r.obi ?? acc.obi;
    acc._lastPrice = r.price;
    acc.streak = r.streak;
    acc.room = r.room;
    acc.cum_net = r.cum_net;
    acc.cum_value = r.cum_value;
    acc.cum_buy = r.cum_buy;
    acc.cum_sell = r.cum_sell;
    acc.cum_ratio = r.cum_ratio;
    if (r.divergence) acc.divergence = r.divergence;
    if (r.room_status) acc.room_status = r.room_status;
    if (r.rule) acc.rule = true;
    if (r.strong) acc.strong = true;
  }
  return Array.from(groups.values()).filter(acc => acc._count === acc._expected).map(acc => {
    acc.ratio = acc.value > 0 ? acc.net / acc.value : 0;
    acc.whale_ratio = acc.value > 0 ? Math.min(1.0, acc.whale_val / acc.value) : 0;
    acc.fpr = acc.value > 0 ? (acc.buy + acc.sell) / acc.value : 0;
    acc.price = acc._lastPrice;
    acc.price_return = acc._firstPrice > 0 ? (acc._lastPrice / acc._firstPrice - 1) : 0;
    delete acc._firstPrice;
    delete acc._lastPrice;
    delete acc._count;
    delete acc._expected;
    return acc;
  });
}

function cumulativeRows(baseRows) {
  const openings = new Map();
  for (const r of baseRows) {
    const key = r.board + ":" + r.symbol;
    if (!openings.has(key)) openings.set(key, r.price / (1 + r.price_return));
  }
  return baseRows.map(r => ({
    ...r,
    buy: r.cum_buy ?? r.buy,
    sell: r.cum_sell ?? r.sell,
    net: r.cum_net ?? r.net,
    value: r.cum_value ?? r.value,
    ratio: r.cum_ratio ?? (r.cum_value > 0 ? r.cum_net / r.cum_value : r.ratio),
    whale_val: r.cum_whale ?? r.whale_val,
    whale_ratio: (r.cum_value && r.cum_value > 0) ? Math.min(1.0, (r.cum_whale ?? r.whale_val) / r.cum_value) : r.whale_ratio,
    delta: r.cum_delta ?? r.delta,
    fpr: (r.cum_value ?? r.value) > 0 ? ((r.cum_buy ?? r.buy) + (r.cum_sell ?? r.sell)) / (r.cum_value ?? r.value) : 0,
    price_return: r.price / openings.get(r.board + ":" + r.symbol) - 1,
  }));
}

function prepareRows(rawRows) {
  const tf = $("timeframe")?.value || "15";
  const wlOnly = $("watchlist-filter")?.value === "custom";
  let filtered = filterWatchlist(rawRows, wlOnly);
  if (tf === "30") return aggregateRows(filtered, 2);
  if (tf === "60") return aggregateRows(filtered, 4);
  if (tf === "cum") return cumulativeRows(filtered);
  return filtered;
}

function heatSymbols() {
  return [...new Set(chartData.rows.map(row => row.symbol))].sort();
}

function element(tag, text, className) {
  const item = document.createElement(tag);
  if (text !== undefined) item.textContent = text;
  if (className) item.className = className;
  return item;
}

function options(select, values, label, selected) {
  select.replaceChildren(...values.map(value => new Option(label(value), value, false, value === selected)));
  select.disabled = !values.length;
}

function status() {
  const labels = {
    demo: "Dữ liệu mô phỏng", waiting: "Chưa nhận dữ liệu SSI",
    receiving: "Đang nhận SSI", connected: "Đã kết nối SSI", connecting: "Đang kết nối SSI",
    retrying: "Đang kết nối lại", stale: "Bộ thu SSI chưa cập nhật",
    auth_error: "SSI từ chối kết nối", stopped: "Bộ thu SSI đã dừng",
  };
  $("feed").textContent = labels[data.state] || labels.waiting;
  $("feed").dataset.state = data.state;
  const marketLast = marketMonitorFacts(data.monitor).latest;
  const latest = [data.last,marketLast].filter(stamp=>stamp && Number.isFinite(Date.parse(stamp))).sort((a,b)=>Date.parse(b)-Date.parse(a))[0];
  $("freshness").textContent = data.source === "demo" ? "Mô phỏng · "+(data.day ? dayLabel(data.day) : "chưa có phiên")+" · UTC+7" : latest
    ? "Mẫu SSI nội ngày mới nhất " + observed(latest) + " · UTC+7"
    : data.daily?.fetched_at ? "Lấy dữ liệu SSI (toàn kho): "+observed(data.daily.fetched_at)+" · UTC+7 · phiên "+dayLabel(data.day)
    : data.daily?.records && data.day ? "Phiên cuối ngày: "+dayLabel(data.day)+" · chưa lưu giờ lấy dữ liệu" : "Chưa có thời điểm quan sát SSI · UTC+7";
  $("market-label").textContent = data.scope.label;
  const universe = data.scope.tracked ? count.format(data.scope.tracked) + " cổ phiếu trong danh mục SSI." : "";
  const membership = data.scope.as_of ? " Thành phần ngày " + dayLabel(data.scope.as_of) + "." : "";
  $("notice").textContent = data.source === "demo"
    ? "Mô phỏng từ các mã có dữ liệu SSI đủ điều kiện trong phạm vi đã chọn."
    : [universe + membership, "Tự làm mới mỗi 30 giây."].filter(Boolean).join(" ");
}

function scopeOptions() {
  const select = $("scope");
  const groups = [["board", "Sàn giao dịch"], ["index", "Rổ chỉ số"]];
  const previous = document.activeElement === select;
  if (previous && select.value === data.scope.key && select.options.length === data.scopes.length) return;
  select.replaceChildren(...groups.map(([key, label]) => {
    const items = data.scopes.filter(scope => scope.group === key);
    if (!items.length) return null;
    const group = document.createElement("optgroup");
    group.label = label;
    group.append(...items.map(scope => new Option(scope.label, scope.key, false, scope.key === data.scope.key)));
    return group;
  }).filter(Boolean));
  select.disabled = false;
}

function benchmarks() {
  const current = document.activeElement?.dataset.benchmark;
  const list = $("benchmark-list");
  $("benchmarks").hidden = !data.benchmarks.length;
  $("benchmark-date").textContent = data.benchmark_day
    ? "Điểm đóng cửa SSI · " + dayLabel(data.benchmark_day) : "Điểm đóng cửa SSI";
  list.replaceChildren(...data.benchmarks.map(index => {
    const button = element("button", undefined, "benchmark");
    button.type = "button";
    button.dataset.benchmark = index.key;
    button.setAttribute("aria-pressed", String(index.key === data.scope.key));
    button.addEventListener("click", () => {
      liveScope = index.key;
      refresh();
    });
    const close = index.close != null && index.close !== "" ? Number(index.close) : NaN;
    const change = index.change_pct != null && index.change_pct !== "" ? Number(index.change_pct) : NaN;
    button.append(element("span", index.name, "benchmark-name"),
      element("strong", Number.isFinite(close) ? count.format(close) : "—"),
      element("span", Number.isFinite(change) ? percent.format(change / 100) : "—", direction(change)));
    return button;
  }));
  if (current) {
    Array.from(list.children).find(button => button.dataset.benchmark === current)?.focus({preventScroll: true});
  }
}

function dailyPanel() {
  const daily = data.daily;
  $("daily-panel").hidden = !daily;
  if (!daily) return;
  $("daily-caption").textContent = data.scope.label + " · " + dayLabel(data.day) + " · SSI FastConnect";
  if (daily.flagged) $("daily-caption").textContent += " · Tạm loại " + count.format(daily.flagged) +
    " bản ghi có mua/bán ngoại vượt thanh khoản đã lưu; cần đối chiếu đơn vị hoặc thỏa thuận.";
  const index = daily.index;
  const hasIndex = index?.close != null && index.close !== "" && Number.isFinite(Number(index.close));
  $("daily-index").hidden = !hasIndex;
  if (hasIndex) {
    const change = index.change_pct;
    $("daily-index").textContent = index.name + " " + count.format(Number(index.close)) + " điểm" +
      (change != null && change !== "" && Number.isFinite(Number(change)) ? " · " + percent.format(Number(change) / 100) : "");
  }
  const metrics = [
    ["Mua bán ròng theo mã", daily.net === null ? "—" : money(daily.net)],
    ["Mã đủ điều kiện tổng hợp", daily.records
      ? count.format(daily.complete) + " / " + count.format(daily.records) : "—"],
    ["Mã đã kiểm tra", count.format(daily.checked) + (data.scope.tracked ? " / " + count.format(data.scope.tracked) : "")],
  ];
  $("daily-metrics").replaceChildren(...metrics.map(([label, value], position) => {
    const item = element("div");
    item.append(element("dt", label), element("dd", value, position === 0 ? direction(daily.net) : ""));
    return item;
  }));
  $("daily-details").hidden = !daily.leaders.length;
  const table = element("table", undefined, "ranking");
  const headers = table.createTHead().insertRow();
  ["Mã", "Sàn", "Mua ngoại", "Bán ngoại", "Mua bán ròng"].forEach((title, i) => {
    const th = element("th", title, i > 1 ? "number" : "");
    th.scope = "col";
    headers.append(th);
  });
  const body = table.createTBody();
  for (const row of daily.leaders) {
    const tr = body.insertRow();
    const th = element("th", row.symbol);
    th.scope = "row";
    tr.append(th, element("td", row.board === "UPCOM" ? "UPCoM" : row.board));
    for (const key of ["buy", "sell", "net"]) {
      const value = money(row[key]);
      tr.append(element("td", key === "net" ? value : value.replace(/^\+/, ""), "number"));
    }
  }
  $("daily-table").replaceChildren(table);
}

function choose(row) {
  activeSlot = row.slot;
  activeSymbol = row.symbol;
  heatPage = Math.floor(heatSymbols().indexOf(activeSymbol) / heatPageSize);
  $("slot").value = activeSlot;
  render(true);
}

function revealCell(cell, scroller) {
  const area = scroller.getBoundingClientRect();
  const bounds = cell.getBoundingClientRect();
  const labelWidth = scroller.querySelector(".symbol").getBoundingClientRect().width;
  if (bounds.left < area.left + labelWidth) scroller.scrollLeft += bounds.left - area.left - labelWidth;
  if (bounds.right > area.right) scroller.scrollLeft += bounds.right - area.right;
}

function heatmap(reveal) {
  const table = element("table", undefined, "heat");
  table.setAttribute("aria-label", "Tỷ trọng mua bán ròng theo mã và thời gian");
  const head = table.createTHead().insertRow();
  head.append(element("th", "Mã", "symbol"));
  slots.forEach(slot => head.append(element("th", slot, slot === activeSlot ? "active-hour" : "")));
  const map = new Map(chartData.rows.map(row => [row.symbol + row.slot, row]));
  const body = table.createTBody();
  const symbols = heatSymbols();
  const pages = Math.max(1, Math.ceil(symbols.length / heatPageSize));
  heatPage = Math.max(0, Math.min(heatPage, pages - 1));
  $("heat-pages").hidden = pages === 1;
  $("heat-page").textContent = "Trang " + (heatPage + 1) + " / " + pages;
  $("heat-prev").disabled = heatPage === 0;
  $("heat-next").disabled = heatPage === pages - 1;
  const start = heatPage * heatPageSize;
  for (const symbol of symbols.slice(start, start + heatPageSize)) {
    const tr = body.insertRow();
    const label = element("th", symbol, "symbol");
    label.scope = "row";
    tr.append(label);
    for (const slot of slots) {
      const td = tr.insertCell();
      const row = map.get(symbol + slot);
      const pending = timer && slot > activeSlot;
      if (!row || pending) {
        const missing = element("span", pending ? "" : "–", "missing");
        missing.setAttribute("aria-label", pending ? "Chưa phát đến mốc này" : "Thiếu dữ liệu");
        td.append(missing);
        continue;
      }
      const button = element("button", undefined, "cell");
      button.type = "button";
      let dir = "buy";
      let intensity = 0;
      let title = "";
      if (heatMode === "cvd") {
        const delta = row.delta || 0;
        dir = delta < 0 ? "sell" : "buy";
        const shares = (row.value && row.price) ? Math.max(1, row.value / row.price) : 1e5;
        const deltaRatio = Math.abs(delta) / shares;
        intensity = Math.min(1, deltaRatio / 0.15) * 100;
        title = symbol + " · " + slot + " · CVD Δ: " + (delta > 0 ? "+" : "") + count.format(delta) + " CP (" + percent.format(deltaRatio) + ")";
      } else {
        dir = row.ratio < 0 ? "sell" : "buy";
        intensity = Math.min(1, Math.abs(row.ratio) / heatLimit) * 100;
        title = symbol + " · " + slot + " · " + percent.format(row.ratio);
      }
      button.dataset.direction = dir;
      button.style.setProperty("--intensity", intensity + "%");

      const isConfluence = row.confluence === "TRIPLE_CONFLUENCE" ||
        (row.net >= 500e6 && row.ratio >= 0.15 && (row.whale_ratio || 0) >= 0.35 && (row.delta || 0) > 0 && (row.obi || 0) >= 0.10);
      if (isConfluence) {
        button.classList.add("has-confluence");
        title += " · 🌟 [Siêu gom hàng]";
      } else if (row.divergence === "BULLISH_ABSORPTION") {
        button.classList.add("has-divergence-bullish");
        title += " · 🟢 [Hấp thụ gom]";
      } else if (row.divergence === "BEARISH_DISTRIBUTION") {
        button.classList.add("has-divergence-bearish");
        title += " · 🔴 [Phân phối xả]";
      }
      button.title = title;
      button.dataset.focus = "heat-" + symbol + "-" + slot;
      button.tabIndex = -1;
      button.setAttribute("aria-label", button.title);
      button.setAttribute("aria-pressed", String(symbol === activeSymbol && slot === activeSlot));
      button.addEventListener("click", () => { stop(); choose(row); });
      td.append(button);
    }
  }
  const scroller = $("heat");
  const left = scroller.scrollLeft;
  scroller.replaceChildren(table);
  scroller.scrollLeft = left;
  const target = table.querySelector('[aria-pressed="true"]') || table.querySelector("button");
  if (target) {
    target.tabIndex = 0;
    if (reveal) revealCell(target, scroller);
  }
  table.addEventListener("keydown", event => {
    const moves = {ArrowLeft: [-1, 0], ArrowRight: [1, 0], ArrowUp: [0, -1], ArrowDown: [0, 1]};
    if (!moves[event.key] || !event.target.matches(".cell")) return;
    event.preventDefault();
    const [dx, dy] = moves[event.key];
    const cell = event.target.closest("td");
    let x = cell.cellIndex + dx;
    let y = cell.parentElement.sectionRowIndex + dy;
    while (body.rows[y] && x > 0 && x < body.rows[y].cells.length) {
      const button = body.rows[y].cells[x].querySelector("button");
      if (button) {
        table.querySelector('button[tabindex="0"]').tabIndex = -1;
        button.tabIndex = 0;
        button.focus({preventScroll: true});
        revealCell(button, scroller);
        return;
      }
      x += dx;
      y += dy;
    }
  });
}

function profile() {
  const totals = new Map();
  for (const row of chartData.rows) {
    if (!timer || row.slot <= activeSlot) {
      totals.set(row.slot, (totals.get(row.slot) || 0) + row.net);
    }
  }
  const peak = Math.max(1e9, ...Array.from(totals.values(), Math.abs));
  const step = 10 ** Math.floor(Math.log10(peak));
  const bound = Math.ceil(peak / step) * step;
  const chart = $("profile-chart");
  const axis = element("div", undefined, "profile-axis");
  for (const tick of [bound, 0, -bound]) axis.append(element("span", amount.format(tick / 1e9)));
  const plot = element("div", undefined, "profile-plot");
  plot.style.setProperty("--slots", slots.length);
  slots.forEach((slot, i) => {
    const total = totals.get(slot);
    const column = element("div", undefined, "profile-column");
    if (slot === activeSlot) column.classList.add("current");
    if (total !== undefined) {
      column.title = slot + " · " + money(total);
      const bar = element("span", undefined, "profile-bar " + (total < 0 ? "sell" : "buy"));
      bar.style.setProperty("--bar-height", Math.abs(total) / bound * 50 + "%");
      column.append(bar);
    }
    if (i === 0 || i === slots.length - 1 || i % 4 === 0) {
      column.append(element("span", slot, "profile-tick"));
    }
    plot.append(column);
  });
  chart.setAttribute("aria-label", "Mua bán ròng theo từng mốc. " +
    Array.from(totals, ([slot, total]) => slot + " " + money(total)).join(". "));
  chart.replaceChildren(axis, plot);
}

function ranking(rows) {
  const table = element("table", undefined, "ranking");
  const head = table.createTHead().insertRow();
  const hints = {
    "Cá voi %": "Tỷ trọng lệnh khớp từ 500 triệu đồng trong tổng giá trị khớp. Tính trên toàn thị trường, không phải lệnh của khối ngoại.",
    "CVD Delta": "Khối lượng mua chủ động trừ bán chủ động theo tick rule. Ước lượng trên toàn thị trường, không xác định lệnh của nhà đầu tư ngoại.",
    "OBI": "Độ lệch sổ lệnh 3 bước giá. Để trống khi chưa có nguồn sổ lệnh; bộ thu chưa đăng ký quote.",
  };
  ["Mã", "Ròng ngoại", "% GTGD", "Cá voi %", "CVD Delta", "OBI", "Tín hiệu"].forEach((label, i) => {
    const th = element("th", label, i >= 1 && i <= 5 ? "number" : "");
    if (hints[label]) th.title = hints[label];
    head.append(th);
  });
  const body = table.createTBody();
  for (const row of [...rows].sort((a, b) => b.ratio - a.ratio)) {
    const tr = body.insertRow();
    if (row.symbol === activeSymbol) tr.className = "selected";
    const th = element("th");
    th.scope = "row";
    const button = element("button", row.symbol);
    button.type = "button";
    button.dataset.focus = "ranking-" + row.symbol;
    button.addEventListener("click", () => { stop(); choose(row); });
    th.append(button);
    tr.append(th);

    // Mua bán ròng ngoại
    tr.append(element("td", money(row.net), "number " + direction(row.net)));
    // % GTGD ngoại
    tr.append(element("td", percent.format(row.ratio), "number"));
    // Tỷ trọng lệnh cá voi (>= 500tr)
    const wRatio = (row.whale_ratio || 0) * 100;
    tr.append(element("td", wRatio > 0 ? wRatio.toFixed(0) + "%" : "0%", "number" + (wRatio >= 40 ? " positive" : "")));
    // Khớp lệnh chủ động Delta (Tick rule)
    const d = row.delta || 0;
    tr.append(element("td", (d > 0 ? "+" : "") + count.format(d), "number " + direction(d)));
    // Order book imbalance (OBI Top 3) with visual depth meter
    const hasObi = typeof row.obi === "number" && Number.isFinite(row.obi);
    const obi = hasObi ? (row.obi > 0 ? "+" : "") + (row.obi * 100).toFixed(0) + "%" : "—";
    const obiDir = hasObi ? (row.obi > .1 ? "positive" : row.obi < -.1 ? "negative" : "") : "";
    const obiTd = element("td", undefined, "number " + obiDir);
    if (hasObi) {
      const obiMeter = element("span", undefined, "obi-meter");
      const bidPct = Math.round(Math.max(0, Math.min(100, (row.obi + 1) / 2 * 100)));
      const askPct = 100 - bidPct;
      obiMeter.title = `Dư mua: ${bidPct}% | Dư bán: ${askPct}%`;
      const bidBar = element("span", undefined, "obi-bar-bid");
      bidBar.style.width = bidPct + "%";
      const askBar = element("span", undefined, "obi-bar-ask");
      askBar.style.width = askPct + "%";
      obiMeter.append(bidBar, askBar);
      obiTd.append(obiMeter, document.createTextNode(obi));
    } else {
      obiTd.textContent = "—";
    }
    tr.append(obiTd);

    const signalTd = element("td");
    const isConfluence = row.confluence === "TRIPLE_CONFLUENCE" ||
      (row.net >= 500e6 && row.ratio >= 0.15 && wRatio >= 35 && d > 0 && (row.obi || 0) >= 0.10);
    const isDipAbsorber = data?.dip_absorption && data.dip_absorption.includes(row.symbol);
    if (isConfluence) {
      signalTd.append(element("span", "🌟 Siêu gom", "badge badge-confluence"));
    } else if (isDipAbsorber) {
      signalTd.append(element("span", "🛡️ Kháng giảm", "badge badge-bullish"));
    } else if (row.divergence === "BULLISH_ABSORPTION") {
      signalTd.append(element("span", "Mua / giá giảm", "badge badge-bullish"));
    } else if (row.divergence === "BEARISH_DISTRIBUTION") {
      signalTd.append(element("span", "Bán / giá tăng", "badge badge-bearish"));
    } else if (wRatio >= 50 && d > 0) {
      signalTd.append(element("span", "Lệnh lớn · Δ+", "badge badge-whale"));
    } else if (row.room_status === "CRITICAL") {
      signalTd.append(element("span", "Cạn room", "badge badge-critical"));
    } else if (row.room_status === "LOW") {
      signalTd.append(element("span", "Room thấp", "badge badge-low"));
    }
    tr.append(signalTd);
  }
  $("ranking").replaceChildren(table);
  const selected = rows.find(row => row.symbol === activeSymbol);
  $("ranking-caption").textContent = "Cửa sổ kết thúc lúc " + activeSlot;
  $("heat-selection").textContent = selected
    ? selected.symbol + " · " + activeSlot + " · " + percent.format(selected.ratio)
    : activeSlot;
  const detail = $("detail");
  if (!selected) {
    detail.textContent = "Chọn mã để xem chi tiết.";
    return;
  }
  const title = element("div", undefined, "detail-title");
  title.append(element("strong", selected.symbol + " · " + (selected.board === "UPCOM" ? "UPCoM" : selected.board)),
    element("span", money(selected.net), direction(selected.net)));
  const fields = element("dl", undefined, "detail-fields");
  const values = [
    ["Mua ngoại", money(selected.buy).replace(/^\+/, "")],
    ["Bán ngoại", money(selected.sell).replace(/^\+/, "")],
    ["Biến động giá", percent.format(selected.price_return)],
    ["Tham chiếu lịch sử", count.format(selected.history) + " phiên"],
    ["Lệnh lớn toàn thị trường (≥500tr)", money(selected.whale_val || 0).replace(/^\+/, "") + " (" + ((selected.whale_ratio || 0) * 100).toFixed(1) + "% GTGD)"],
    ["Khớp chủ động (Tick)", (selected.delta > 0 ? "+" : "") + count.format(selected.delta || 0) + " CP (CVD: " + count.format(selected.cum_delta || 0) + ")"],
    ["Độ lệch sổ lệnh (OBI)", selected.obi != null ? ((selected.obi > 0 ? "+" : "") + (selected.obi * 100).toFixed(1) + "% (" + (selected.obi > 0.15 ? "Dư mua" : selected.obi < -0.15 ? "Dư bán" : "Cân bằng") + ")") : "—"],
    ["Tỷ lệ tham gia ngoại", selected.fpr != null ? ((selected.fpr * 100).toFixed(1) + "% GTGD") : "—"],
  ];
  if (selected.cum_net != null) values.push(["Lũy kế ròng trong ngày", money(selected.cum_net)]);
  if (selected.room !== null) values.push(["Room ngoại", count.format(selected.room) + " CP"]);
  if (selected.reaction) values.push(["Phản ứng giá", selected.reaction]);
  if (selected.deal) values.push(["Thỏa thuận trong ngày", money(selected.deal)]);
  if (selected.etf?.length) values.push(["Lịch cơ cấu", selected.etf.map(e => e.name).join(", ")]);
  for (const [label, value] of values) {
    const field = element("div");
    field.append(element("dt", label), element("dd", value));
    fields.append(field);
  }
  detail.replaceChildren(title, fields);
  const selectedConfluence = selected.confluence === "TRIPLE_CONFLUENCE" ||
    (selected.net >= 500e6 && selected.ratio >= 0.15 && (selected.whale_ratio || 0) >= 0.35 && (selected.delta || 0) > 0 && (selected.obi || 0) >= 0.10);
  const isSelectedDip = data?.dip_absorption && data.dip_absorption.includes(selected.symbol);
  if (selectedConfluence) {
    detail.append(element("p", "🌟 Siêu gom hàng: Ngoại mua ròng + Cá voi nội gom + CVD mua chủ động áp đảo (OBI > 0).", "detail-alert positive"));
  } else if (isSelectedDip) {
    detail.append(element("p", "🛡️ Kháng đà giảm: Cổ phiếu giữ được lực mua chủ động (CVD > 0) và khối ngoại gom ròng khi chỉ số chung điều chỉnh.", "detail-alert positive"));
  } else if (selected.divergence === "BULLISH_ABSORPTION") {
    detail.append(element("p", "Phân kỳ: mua ròng mạnh khi giá giảm; cần kiểm chứng.", "detail-alert positive"));
  } else if (selected.divergence === "BEARISH_DISTRIBUTION") {
    detail.append(element("p", "Phân kỳ: bán ròng mạnh khi giá tăng; cần kiểm chứng.", "detail-alert negative"));
  }
  if (selected.room_status === "CRITICAL") {
    detail.append(element("p", "⚠️ Cảnh báo: Sắp cạn room ngoại (< 500k CP)", "detail-alert"));
  } else if (selected.room_status === "LOW") {
    detail.append(element("p", "ℹ️ Room ngoại ở mức thấp (< 2M CP)", "detail-alert"));
  }
  if (selected.rule) detail.append(element("p", "Vượt ngưỡng lịch sử", "detail-alert"));
  if (selected.strong) detail.append(element("p", "Cảnh báo mạnh", "detail-alert"));

  const chartBtn = element("button", "Xem đồ thị và chi tiết " + selected.symbol, "btn-symbol-chart");
  chartBtn.type = "button";
  chartBtn.addEventListener("click", () => openSymbolModal(selected.symbol));
  detail.append(chartBtn);
}

const horizons = [["15m", "+15 phút"], ["close", "Cuối phiên"], ["t3", "T+3"]];
let cumulativeKey = "";

function statCell(stat) {
  if (!stat) return element("td", "—", "number");
  const text = outcomePercent.format(stat.mean);
  const cell = element("td", text, "number");
  cell.title = "Trung vị " + outcomePercent.format(stat.median) + (stat.ci
    ? " · KTC95 " + outcomePercent.format(stat.ci[0]) + " đến " + outcomePercent.format(stat.ci[1])
    : " · chưa đủ 5 phiên cho khoảng tin cậy");
  return cell;
}

async function cumulativeStudy() {
  const note = $("cumulative-note");
  const target = $("cumulative-results");
  if (!data || data.source !== "ssi") {
    cumulativeKey = "";
    target.replaceChildren();
    note.hidden = false;
    note.textContent = "Kết quả lũy kế chỉ tính trên dữ liệu SSI đã lưu, không tính trên mô phỏng.";
    return;
  }
  const key = [data.scope.key, data.day, $("exclude-noise").checked].join("|");
  if (key === cumulativeKey) return;
  note.hidden = false;
  note.textContent = "Đang tính kết quả lũy kế…";
  try {
    const query = new URLSearchParams({scope: data.scope.key, last: "20", top: "20",
      exclude_noise: $("exclude-noise").checked ? "1" : "0"});
    const response = await fetch("/api/evaluation?" + query);
    if (!response.ok) throw new Error("HTTP " + response.status);
    const result = await response.json();
    const rows = [];
    for (const [horizon, label] of horizons) {
      for (const [population, title] of [["all", "Tất cả"], ["top", "Top " + result.top_k + "/phiên"]]) {
        const group = result.horizons?.[horizon]?.[population];
        const row = element("tr");
        const header = element("th", label);
        header.scope = "row";
        row.append(header, element("td", title), element("td", String(group?.raw?.n ?? 0), "number"),
          statCell(group?.raw), statCell(group?.control), statCell(group?.market),
          element("td", group?.raw ? Math.round(group.raw.hit_rate * 100) + "%" : "—", "number"));
        rows.push(row);
      }
    }
    target.replaceChildren(...rows);
    note.textContent = result.events
      ? count.format(result.events) + " sự kiện trong " + result.days.length + " phiên gần nhất."
      : "Chưa có sự kiện nào trong các phiên đã lưu.";
    cumulativeKey = key;
  } catch (error) {
    note.textContent = "Chưa tính được kết quả lũy kế. Hãy thử lại.";
  }
}
const returnLabel = value => typeof value === "number" ? outcomePercent.format(value) : "—";

function study() {
  $("study-heading").textContent = chartData.source === "demo"
    ? "Dòng tiền ngoại: đối chiếu mô phỏng" : "Đối chiếu cảnh báo dòng tiền ngoại";
  const rows = horizons.map(([key, label]) => {
    const result = timer ? null : chartData.study?.[key];
    const row = element("tr");
    const header = element("th", label);
    header.scope = "row";
    row.append(header, element("td", returnLabel(result?.alert), "number"),
      element("td", returnLabel(result?.control), "number"),
      element("td", String(result?.n ?? 0), "number"));
    return row;
  });
  $("study-results").replaceChildren(...rows);
  const note = $("event-note");
  const events = chartData.etf_events || [];
  note.hidden = !events.length && !chartData.context_error;
  if (chartData.context_error) note.textContent = "Không đọc được dữ liệu công bố ETF.";
  else note.replaceChildren(...events.map(event => {
    const link = element("a", event.name);
    link.href = event.source;
    link.target = "_blank";
    link.rel = "noopener";
    const item = element("span");
    item.append(link, document.createTextNode(" "));
    return item;
  }));
}

function alerts() {
  if (!chartData?.rows.length) return;
  const ai = $("method").value === "ai";
  const exclude = $("exclude-noise").checked;
  const current = prepareEventRows().filter(row => row.slot <= activeSlot &&
    (!exclude || !(row.etf?.length || row.deal)));
  const evaluated = current.filter(row => ai ? typeof row.ai === "number" : typeof row.rule === "boolean");
  const items = ai ? evaluated : current.filter(row => row.rule || row.strong);
  const key = ai ? "ai" : "severity";
  items.sort((a, b) => Number(b.strong) - Number(a.strong) || (b[key] ?? 0) - (a[key] ?? 0) ||
    Math.abs(b.net) - Math.abs(a.net) || a.slot.localeCompare(b.slot) || a.symbol.localeCompare(b.symbol));
  let note;
  if (!evaluated.length && !items.length) {
    note = ai ? "Chưa đủ dữ liệu để chấm điểm bằng Isolation Forest."
      : "Chưa thể đánh giá. Cần 20 phiên hợp lệ cho cùng mã và khung giờ.";
  } else if (!items.length) {
    note = "Đến " + activeSlot + ", chưa có quan sát nào vượt ngưỡng.";
  } else {
    note = "Đến " + activeSlot + (ai ? " · Xếp theo điểm khác thường." : " · Xếp theo mức lệch so với lịch sử cùng giờ.");
  }
  if (evaluated.length && evaluated.length < current.length) {
    note += " Đã đánh giá " + evaluated.length + "/" + current.length + " quan sát.";
  }
  $("model-note").textContent = note;
  $("alert-list").replaceChildren(...items.slice(0, 5).map(row => {
    const item = element("li");
    const button = element("button", row.symbol + " · " + row.slot);
    button.type = "button";
    button.dataset.focus = "alert-" + row.symbol + "-" + row.slot;
    button.addEventListener("click", () => {
      const event = eventCandidates().find(event => event.symbol === row.symbol && event.board === row.board && event.slot === row.slot);
      if (event) openEvent(event.id);
      else { stop(); $("timeframe").value = "15"; renderAnalysis(true); choose(row); }
    });
    const context = ai
      ? " · Thanh khoản " + count.format(Math.round(row.relative_value * 100) / 100) + "× thông thường · Giá " + percent.format(row.price_return)
      : row.rule ? " · Khoảng tham chiếu " + percent.format(row.low) + " đến " + percent.format(row.high) : "";
    const outcomes = timer ? "" :
      " · " + horizons.map(([key, label]) => label + " " + returnLabel(row.returns?.[key])).join(" / ");
    item.append(button, document.createTextNode(" · " + (row.net >= 0 ? "Mua ròng " : "Bán ròng ") +
      money(Math.abs(row.net)).replace(/^\+/, "") + " · " + percent.format(row.ratio) + " GTGD" +
      " · " + row.reaction + context + outcomes));
    return item;
  }));
}

function render(reveal = false) {
  const focus = document.activeElement?.dataset.focus;
  study();
  const hasRows = Boolean(slots.length);
  $("heat-empty").hidden = hasRows;
  $("heat").hidden = !hasRows;
  $("heat-legend").hidden = !hasRows;
  $("profile-panel").hidden = !hasRows;
  $("ranking-panel").hidden = !hasRows;
  $("session-metrics").hidden = !hasRows;
  $("heat-selection").hidden = !hasRows;
  document.querySelector(".market-grid").classList.toggle("is-empty", !hasRows);
  if (!slots.length) {
    for (const id of ["net", "ratio", "breadth", "alerts-count", "heat-selection"]) $(id).textContent = "—";
    $("net").className = "";
    $("heat").replaceChildren(element("p", "Chưa có tỷ trọng theo mã và mốc giờ.", "analysis-placeholder"));
    $("heat-pages").hidden = true;
    $("profile-chart").replaceChildren(element("p", "Chưa có số liệu mua bán ròng theo mốc giờ.", "analysis-placeholder"));
    $("profile-chart").setAttribute("aria-label", "Chưa có dữ liệu mua bán ròng nội phiên.");
    $("ranking-caption").textContent = "Chưa có cửa sổ để xếp hạng.";
    $("detail").textContent = "Chi tiết từng mã sẽ hiện khi có dữ liệu.";
    $("ranking").replaceChildren();
    $("model-note").textContent = "Cảnh báo cần dữ liệu nội phiên và các phiên tham chiếu.";
    $("alert-list").replaceChildren();
    const filtered = $("watchlist-filter").value === "custom";
    $("heat-empty-title").textContent = filtered ? "Danh mục chưa có cửa sổ hợp lệ" : "Chưa có dữ liệu nội phiên để vẽ biểu đồ";
    $("heat-empty-description").textContent = filtered
      ? "Các mã trong danh mục chưa có đủ hai mốc liên tiếp. Hãy chọn Tất cả mã hoặc điều chỉnh danh mục."
      : chartData.source === "demo" ? "Phạm vi đang chọn chưa có mã đủ dữ liệu đầu vào cho mô phỏng. Hãy đổi sàn hoặc rổ chỉ số."
      : "Phiên " + (data.day ? dayLabel(data.day) : "đang chọn") + " · " + data.scope.label +
        ". Bản ghi cuối ngày không tạo được chuỗi 15 phút. Bộ thu cần nhận liên tục bản tin giao dịch và mua bán ngoại từ SSI.";
    $("empty-overview").hidden = !data.daily;
    $("empty-demo").hidden = chartData.source === "demo";
    return;
  }
  const rows = chartData.rows.filter(row => row.slot === activeSlot);
  if (!rows.some(row => row.symbol === activeSymbol)) {
    activeSymbol = [...rows].sort((a, b) => Math.abs(b.ratio) - Math.abs(a.ratio))[0]?.symbol;
  }
  const net = rows.reduce((sum, row) => sum + row.net, 0);
  const value = rows.reduce((sum, row) => sum + row.value, 0);
  $("net").textContent = money(net);
  $("net").className = direction(net);
  $("ratio").textContent = percent.format(net / value);
  $("breadth").textContent = rows.filter(row => row.net > 0).length + " / " + rows.length;
  const available = rows.filter(row => row.rule !== null);
  $("alerts-count").textContent = available.length ? available.filter(row => row.rule).length : "—";
  heatmap(reveal);
  ranking(rows);
  profile();
  alerts();
  if (focus) {
    const replacement = document.querySelector('[data-focus="' + CSS.escape(focus) + '"]');
    if (replacement?.matches(".cell")) {
      const current = $("heat").querySelector('button[tabindex="0"]');
      if (current) current.tabIndex = -1;
      replacement.tabIndex = 0;
    }
    replacement?.focus({preventScroll: true});
  }
}

function stop() {
  if (timer) clearInterval(timer);
  timer = null;
  $("play").textContent = "Phát lại phiên";
}

function play() {
  if (timer) {
    stop();
    render();
    return;
  }
  let index = 0;
  activeSlot = slots[index];
  $("slot").value = activeSlot;
  $("play").textContent = "Dừng phát lại";
  timer = setInterval(() => {
    index++;
    if (index >= slots.length) {
      stop();
      render();
      return;
    }
    activeSlot = slots[index];
    $("slot").value = activeSlot;
    render(true);
  }, 850);
  render(true);
}

function renderAnalysis(reset = false, followLatest = false) {
  const showPreview = data.source === "ssi" && !data.rows.length;
  if (!showPreview) {
    preview = null;
    previewEnabled = false;
  }
  const next = preview || data;
  reset ||= chartData?.source !== next.source || chartData?.day !== next.day;
  const atLatest = slots && activeSlot === slots[slots.length - 1];
  chartData = {
    ...next,
    rows: prepareRows(next.rows || [])
  };
  const symbols = heatSymbols();
  options($("symbol-picker"), symbols, symbol => symbol, symbols.includes(activeSymbol) ? activeSymbol : symbols[0]);
  $("symbol-open").disabled = !symbols.length;
  $("symbol-empty").hidden = Boolean(symbols.length);
  $("evaluation-context").textContent = (chartData.source === "demo" ? "Mô phỏng · " : "SSI · ") +
    chartData.scope.label + (chartData.day ? " · " + dayLabel(chartData.day) : "") +
    " · Kết quả trên dữ liệu cơ sở 15 phút.";
  $("analysis-heading").textContent = "Dòng tiền " + ($("timeframe").selectedOptions[0]?.textContent || "15 phút");
  slots = [...new Set(chartData.rows.map(row => row.slot))].sort();
  if (reset || (followLatest && atLatest) || !slots.includes(activeSlot)) activeSlot = slots[slots.length - 1];
  if (reset) {
    activeSymbol = null;
    heatPage = 0;
    $("modal-symbol").hidden = true;
  }
  const button = $("analysis-preview");
  button.hidden = !showPreview || !slots.length;
  button.setAttribute("aria-pressed", String(previewEnabled));
  button.textContent = previewEnabled ? "Quay lại phân tích SSI" : "Xem biểu đồ mô phỏng";
  const context = $("analysis-context");
  if (chartData.source === "demo") {
    const symbols = heatSymbols().length;
    context.textContent = symbols
      ? "Dữ liệu mô phỏng · " + chartData.scope.label + " · " + count.format(symbols) + " mã · " + dayLabel(chartData.day)
      : "Chưa có mã đủ dữ liệu để mô phỏng cho " + chartData.scope.label + ".";
  } else if (slots.length) {
    context.textContent = data.scope.label + " · " + dayLabel(data.day) + " · SSI FastConnect";
  } else {
    context.textContent = "Chưa có dữ liệu SSI 15 phút cho " + data.scope.label +
      (data.day ? " trong phiên " + dayLabel(data.day) : "") + ".";
  }
  if (slots.length && $("timeframe").value !== "15") context.textContent +=
    " · Cờ bất thường lấy từ cửa sổ gốc 15 phút; khung gộp bỏ phần thiếu và không qua giờ nghỉ.";
  options($("slot"), slots, slot => slot, activeSlot);
  $("play").disabled = slots.length < 2;
  $("method").disabled = !slots.length;
  $("workspace").hidden = false;
  render(reset || (followLatest && atLatest));
}

function togglePreview() {
  stop();
  previewEnabled = !previewEnabled;
  if (!previewEnabled) preview = null;
  refresh();
}

let holdingsVersion = 0;
async function lookupHoldings(event) {
  event?.preventDefault();
  const version = ++holdingsVersion;
  const target = $("holdings-results");
  const symbol = $("holdings-symbol").value.trim().toUpperCase();
  target.textContent = "Đang tải danh mục công bố…";
  try {
    const response = await fetch("/api/holdings?" + new URLSearchParams({symbol}));
    if (!response.ok) throw new Error("HTTP " + response.status);
    const rows = await response.json();
    if (version !== holdingsVersion) return;
    if (!rows.length) {
      target.textContent = "Chưa có hồ sơ công bố đã lưu cho " + symbol + ".";
      return;
    }
    target.replaceChildren(...rows.map(row => {
      const article = element("article");
      const source = element("a", "Nguồn công bố");
      source.href = row.source;
      source.target = "_blank";
      source.rel = "noopener";
      const weights = [];
      if (row.portfolio_pct != null) weights.push(outcomePercent.format(row.portfolio_pct / 100).replace(/^\+/, "") + " tài sản ròng của quỹ");
      if (row.ownership_pct != null) weights.push(outcomePercent.format(row.ownership_pct / 100).replace(/^\+/, "") + " cổ phần của doanh nghiệp");
      article.append(element("strong", row.name + " · " + symbol), element("p",
        [...weights, dayLabel(row.as_of)].join(" · ")));
      if (row.others.length) article.append(element("p", "Vị thế lớn khác cùng ngày: " +
        row.others.map(other => other.symbol + " " + outcomePercent.format(other.portfolio_pct / 100).replace(/^\+/, "")).join(" · ")));
      article.append(source);
      return article;
    }));
  } catch {
    if (version === holdingsVersion) target.textContent = "Không đọc được danh mục công bố. Hãy thử lại.";
  }
}

// A session is worth showing when it has intraday windows or live per-symbol pressure.
function hasSession(payload) {
  return Boolean(payload && ((payload.rows && payload.rows.length) || (payload.monitor && payload.monitor.stocks && payload.monitor.stocks.length)));
}

async function fetchSample(reason) {
  try {
    const query = new URLSearchParams({source: "demo", scope: liveScope, exclude_noise: $("exclude-noise").checked ? "1" : "0"});
    const response = await fetch("/api/radar?" + query);
    if (!response.ok) return null;
    const payload = await response.json();
    return hasSession(payload) ? {payload, reason} : null;
  } catch {
    return null;
  }
}

function showSampleNote(reason) {
  const note = $("sample-note");
  note.hidden = !reason;
  if (!reason) return;
  note.textContent = (reason === "unavailable"
    ? "🧪 Chưa đọc được dữ liệu SSI (bộ thu chưa xuất bản hoặc máy chủ chưa cấu hình) nên đang hiển thị phiên MÔ PHỎNG để xem thử giao diện. "
    : "🧪 Chưa có dữ liệu SSI nội phiên được lưu nên đang hiển thị phiên MÔ PHỎNG để xem thử giao diện. ")
    + "Khi có dữ liệu thật, trang tự chuyển sang phiên thật.";
}

async function refresh(poll = false) {
  const version = ++requestVersion;
  const source = $("source").value;
  if (!poll) {
    stop();
    $("notice").textContent = "Đang tải phiên…";
    $("play").disabled = true;
    $("slot").disabled = true;
  }
  const requestedDay = pinnedDay || "";
  try {
    const query = new URLSearchParams({source, day: requestedDay, scope: liveScope,
      exclude_noise: $("exclude-noise").checked ? "1" : "0"});
    let response = null, next = null, sample = "";
    try {
      response = await fetch("/api/radar?" + query);
      next = response.ok ? await response.json() : null;
    } catch {
      next = null;
    }
    if (source === "ssi" && !sourceChosen && !hasSession(next)) {
      // Never open on an empty dashboard: with no stored intraday session, show the sample session
      // (clearly labelled) and keep asking for real data, so the page switches by itself once it exists.
      const fallback = await fetchSample(next ? "empty" : "unavailable");
      if (fallback) { next = fallback.payload; sample = fallback.reason; }
    }
    if (!next) throw new Error("HTTP " + (response ? response.status : "network"));
    if (version !== requestVersion) return;
    showSampleNote(sample);
    const changed = data?.day !== next.day || data?.source !== next.source || data?.scope?.key !== next.scope.key;
    if (source === "ssi" && previewEnabled && !next.rows.length && preview?.scope.key !== next.scope.key) {
      const demo = await fetch("/api/radar?" + new URLSearchParams({source: "demo", scope: next.scope.key}));
      const nextPreview = demo.ok ? await demo.json() : null;
      if (version !== requestVersion) return;
      preview = nextPreview;
      previewEnabled = Boolean(nextPreview);
    }
    data = next;
    liveScope = data.scope.key;
    scopeOptions();
    status();
    benchmarks();
    dailyPanel();
    dashboardOverview();
    options($("day"), data.days, dayLabel, data.day);
    renderMarketMonitor();
    if (currentView === "evaluation") {loadMarketStudy();cumulativeStudy();}
    renderAnalysis(changed, poll);
    renderPipeline();
    if (currentView === "events") renderEvents();
  } catch {
    if (version !== requestVersion) return;
    $("feed").textContent = "Lỗi tải dữ liệu";
    $("feed").dataset.state = "error";
    $("notice").textContent = "Không đọc được dữ liệu. Kiểm tra máy chủ cục bộ rồi tải lại trang.";
    $("play").disabled = true;
  }
}

// --- Interactive Modal, Charts, Watchlist, CSV Export, and Report ---

function renderDualChart(rows) {
  const container = $("symbol-chart-combined");
  if (!rows || rows.length < 2) {
    container.textContent = "Chưa đủ dữ liệu vẽ đồ thị.";
    return;
  }
  const W = 760;
  const H = 175;
  const pad = { top: 15, right: 30, bottom: 25, left: 60 };
  const pw = W - pad.left - pad.right;
  const ph = H - pad.top - pad.bottom;

  const priceH = ph * 0.46;
  const barY0 = pad.top + ph * 0.52;
  const barH = ph * 0.48;

  const prices = rows.map(r => r.price);
  let minP = Math.min(...prices);
  let maxP = Math.max(...prices);
  if (minP === maxP) { minP *= 0.99; maxP *= 1.01; }

  const nets = rows.map(r => r.net);
  const maxAbsNet = Math.max(1e7, ...nets.map(Math.abs));

  const n = rows.length;
  const colW = Math.max(4, Math.min(22, (pw / n) * 0.65));

  const points = rows.map((r, i) => {
    const x = pad.left + (n === 1 ? pw / 2 : i * (pw / (n - 1)));
    const y = pad.top + priceH - ((r.price - minP) / (maxP - minP)) * priceH;
    return `${x.toFixed(1)},${y.toFixed(1)}`;
  }).join(" ");

  const barZeroY = barY0 + barH / 2;
  let barsSvg = "";
  let ticksSvg = "";

  rows.forEach((r, i) => {
    const x = pad.left + (n === 1 ? pw / 2 : i * (pw / (n - 1)));
    const h = (Math.abs(r.net) / maxAbsNet) * (barH / 2);
    const y = r.net >= 0 ? barZeroY - h : barZeroY;
    const color = r.net >= 0 ? "#528e7b" : "#ac7959";
    barsSvg += `<rect x="${(x - colW / 2).toFixed(1)}" y="${y.toFixed(1)}" width="${colW}" height="${Math.max(1, h).toFixed(1)}" fill="${color}" rx="1"><title>${r.slot}: ${money(r.net)}</title></rect>`;

    if (i === 0 || i === n - 1 || i % Math.ceil(n / 6) === 0) {
      ticksSvg += `<text x="${x.toFixed(1)}" y="${(H - 6)}" text-anchor="middle" fill="#a2b4c9" font-size="10" font-family="ui-monospace, monospace">${r.slot}</text>`;
    }
  });

  const svg = `<svg viewBox="0 0 ${W} ${H}" xmlns="http://www.w3.org/2000/svg">
    <line x1="${pad.left}" y1="${pad.top}" x2="${W - pad.right}" y2="${pad.top}" stroke="#28384d" stroke-dasharray="2,2"/>
    <line x1="${pad.left}" y1="${pad.top + priceH}" x2="${W - pad.right}" y2="${pad.top + priceH}" stroke="#28384d"/>
    <text x="${pad.left - 8}" y="${pad.top + 10}" text-anchor="end" fill="#a2b4c9" font-size="10" font-family="ui-monospace, monospace">${count.format(Math.round(maxP))}</text>
    <text x="${pad.left - 8}" y="${pad.top + priceH}" text-anchor="end" fill="#a2b4c9" font-size="10" font-family="ui-monospace, monospace">${count.format(Math.round(minP))}</text>
    <polyline points="${points}" fill="none" stroke="#a3b9d1" stroke-width="2"/>
    <line x1="${pad.left}" y1="${barZeroY.toFixed(1)}" x2="${W - pad.right}" y2="${barZeroY.toFixed(1)}" stroke="#435774"/>
    <text x="${pad.left - 8}" y="${(barZeroY + 3).toFixed(1)}" text-anchor="end" fill="#a2b4c9" font-size="9" font-family="ui-monospace, monospace">0</text>
    <text x="${pad.left - 8}" y="${(barY0 + 8).toFixed(1)}" text-anchor="end" fill="#a1c8b5" font-size="9" font-family="ui-monospace, monospace">+${amount.format(maxAbsNet/1e9)}tỷ</text>
    <text x="${pad.left - 8}" y="${(barY0 + barH).toFixed(1)}" text-anchor="end" fill="#e4b394" font-size="9" font-family="ui-monospace, monospace">-${amount.format(maxAbsNet/1e9)}tỷ</text>
    ${barsSvg}
    ${ticksSvg}
  </svg>`;

  container.innerHTML = svg;
}

function renderCumulativeChart(rows) {
  const container = $("symbol-chart-cumulative");
  if (!rows || rows.length < 2) {
    container.textContent = "Chưa đủ dữ liệu vẽ đồ thị.";
    return;
  }
  const W = 760;
  const H = 150;
  const pad = { top: 15, right: 30, bottom: 25, left: 60 };
  const pw = W - pad.left - pad.right;
  const ph = H - pad.top - pad.bottom;

  const cumNets = rows.map(r => r.cum_net ?? 0);
  const maxAbs = Math.max(1e7, ...cumNets.map(Math.abs));
  const zeroY = pad.top + ph / 2;

  const n = rows.length;
  const coords = rows.map((r, i) => {
    const x = pad.left + (n === 1 ? pw / 2 : i * (pw / (n - 1)));
    const y = zeroY - ((r.cum_net ?? 0) / maxAbs) * (ph / 2);
    return { x, y };
  });

  const polyPoints = coords.map(c => `${c.x.toFixed(1)},${c.y.toFixed(1)}`).join(" ");
  const areaPath = `M ${coords[0].x.toFixed(1)},${zeroY} ` +
    coords.map(c => `L ${c.x.toFixed(1)},${c.y.toFixed(1)}`).join(" ") +
    ` L ${coords[coords.length - 1].x.toFixed(1)},${zeroY} Z`;

  let ticksSvg = "";
  rows.forEach((r, i) => {
    if (i === 0 || i === n - 1 || i % Math.ceil(n / 6) === 0) {
      const x = pad.left + i * (pw / (n - 1));
      ticksSvg += `<text x="${x.toFixed(1)}" y="${(H - 6)}" text-anchor="middle" fill="#a2b4c9" font-size="10" font-family="ui-monospace, monospace">${r.slot}</text>`;
    }
  });

  const lastNet = cumNets[cumNets.length - 1];
  const lineColor = lastNet >= 0 ? "#528e7b" : "#ac7959";
  const areaColor = lastNet >= 0 ? "rgba(82, 142, 123, 0.2)" : "rgba(172, 121, 89, 0.2)";

  const svg = `<svg viewBox="0 0 ${W} ${H}" xmlns="http://www.w3.org/2000/svg">
    <line x1="${pad.left}" y1="${zeroY}" x2="${W - pad.right}" y2="${zeroY}" stroke="#435774" stroke-dasharray="3,3"/>
    <text x="${pad.left - 8}" y="${zeroY + 3}" text-anchor="end" fill="#a2b4c9" font-size="9" font-family="ui-monospace, monospace">0</text>
    <text x="${pad.left - 8}" y="${pad.top + 9}" text-anchor="end" fill="#a1c8b5" font-size="9" font-family="ui-monospace, monospace">+${amount.format(maxAbs/1e9)}tỷ</text>
    <text x="${pad.left - 8}" y="${H - pad.bottom}" text-anchor="end" fill="#e4b394" font-size="9" font-family="ui-monospace, monospace">-${amount.format(maxAbs/1e9)}tỷ</text>
    <path d="${areaPath}" fill="${areaColor}"/>
    <polyline points="${polyPoints}" fill="none" stroke="${lineColor}" stroke-width="2.5"/>
    ${ticksSvg}
  </svg>`;

  container.innerHTML = svg;
}

function renderCvdChart(rows) {
  const container = $("symbol-chart-cvd");
  if (!container) return;
  if (!rows || rows.length < 2) {
    container.textContent = "Chưa đủ dữ liệu vẽ đồ thị CVD.";
    return;
  }
  const W = 760;
  const H = 150;
  const pad = { top: 15, right: 30, bottom: 25, left: 60 };
  const pw = W - pad.left - pad.right;
  const ph = H - pad.top - pad.bottom;

  const cvdValues = rows.map(r => r.cum_delta ?? 0);
  const maxAbs = Math.max(1000, ...cvdValues.map(Math.abs));
  const zeroY = pad.top + ph / 2;

  const n = rows.length;
  const coords = rows.map((r, i) => {
    const x = pad.left + (n === 1 ? pw / 2 : i * (pw / (n - 1)));
    const y = zeroY - ((r.cum_delta ?? 0) / maxAbs) * (ph / 2);
    return { x, y };
  });

  const polyPoints = coords.map(c => `${c.x.toFixed(1)},${c.y.toFixed(1)}`).join(" ");
  const areaPath = `M ${coords[0].x.toFixed(1)},${zeroY} ` +
    coords.map(c => `L ${c.x.toFixed(1)},${c.y.toFixed(1)}`).join(" ") +
    ` L ${coords[coords.length - 1].x.toFixed(1)},${zeroY} Z`;

  let ticksSvg = "";
  rows.forEach((r, i) => {
    if (i === 0 || i === n - 1 || i % Math.ceil(n / 6) === 0) {
      const x = pad.left + i * (pw / (n - 1));
      ticksSvg += `<text x="${x.toFixed(1)}" y="${(H - 6)}" text-anchor="middle" fill="#a2b4c9" font-size="10" font-family="ui-monospace, monospace">${r.slot}</text>`;
    }
  });

  const lastCvd = cvdValues[cvdValues.length - 1];
  const lineColor = lastCvd >= 0 ? "#528e7b" : "#ac7959";
  const areaColor = lastCvd >= 0 ? "rgba(82, 142, 123, 0.2)" : "rgba(172, 121, 89, 0.2)";

  const svg = `<svg viewBox="0 0 ${W} ${H}" xmlns="http://www.w3.org/2000/svg">
    <line x1="${pad.left}" y1="${zeroY}" x2="${W - pad.right}" y2="${zeroY}" stroke="#435774" stroke-dasharray="3,3"/>
    <text x="${pad.left - 8}" y="${zeroY + 3}" text-anchor="end" fill="#a2b4c9" font-size="9" font-family="ui-monospace, monospace">0</text>
    <text x="${pad.left - 8}" y="${pad.top + 9}" text-anchor="end" fill="#a1c8b5" font-size="9" font-family="ui-monospace, monospace">+${count.format(Math.round(maxAbs))} CP</text>
    <text x="${pad.left - 8}" y="${H - pad.bottom}" text-anchor="end" fill="#e4b394" font-size="9" font-family="ui-monospace, monospace">-${count.format(Math.round(maxAbs))} CP</text>
    <path d="${areaPath}" fill="${areaColor}"/>
    <polyline points="${polyPoints}" fill="none" stroke="${lineColor}" stroke-width="2.5"/>
    ${ticksSvg}
  </svg>`;

  container.innerHTML = svg;
}

async function openSymbolModal(symbol) {
  if (!chartData?.rows) return;
  const modal = $("modal-symbol");
  $("modal-symbol-title").textContent = "Cổ phiếu " + symbol;
  $("modal-symbol-subtitle").textContent = dayLabel(chartData?.day || data.day) + " · " + (chartData?.scope?.label || "Thị trường");

  const rawSymbolRows = (preview || data).rows.filter(r => r.symbol === symbol && (!timer || r.slot <= activeSlot))
    .sort((a, b) => a.slot.localeCompare(b.slot));
  if (!rawSymbolRows.length) return;
  modal.hidden = false;
  setView("symbol");
  $("symbol-picker").value = symbol;

  const lastRow = rawSymbolRows[rawSymbolRows.length - 1];
  const firstRow = rawSymbolRows[0];
  const totalBuy = rawSymbolRows.reduce((sum, r) => sum + r.buy, 0);
  const totalSell = rawSymbolRows.reduce((sum, r) => sum + r.sell, 0);
  const totalNet = totalBuy - totalSell;
  const totalVal = rawSymbolRows.reduce((sum, r) => sum + r.value, 0);
  const priceChange = firstRow.price > 0 ? (lastRow.price / firstRow.price - 1) : 0;
  const divCount = rawSymbolRows.filter(r => r.divergence).length;

  const totalWhale = rawSymbolRows.reduce((sum, r) => sum + (r.whale_val || 0), 0);
  const whaleRatio = totalVal > 0 ? (totalWhale / totalVal) : 0;
  const finalCvd = lastRow.cum_delta ?? 0;
  const lastObi = lastRow.obi != null ? (lastRow.obi * 100).toFixed(0) + "%" : "—";
  const fpr = totalVal > 0 ? ((totalBuy + totalSell) / totalVal) : 0;

  const statsContainer = $("modal-symbol-stats");
  const stats = [
    ["Giá gần nhất", count.format(lastRow.price) + " ₫ (" + percent.format(priceChange) + ")", direction(priceChange)],
    ["Mua bán ròng ngoại", money(totalNet), direction(totalNet)],
    ["Thanh khoản khớp", money(totalVal).replace(/^\+/, "")],
    ["Tham gia ngoại (FPR)", percent.format(fpr)],
    ["Lệnh lớn toàn thị trường (≥500tr)", money(totalWhale).replace(/^\+/, "") + " (" + percent.format(whaleRatio) + ")"],
    ["CVD Lũy kế phiên", (finalCvd > 0 ? "+" : "") + count.format(finalCvd) + " CP", direction(finalCvd)],
    ["Độ lệch sổ lệnh (OBI)", (lastRow.obi > 0 ? "+" : "") + lastObi, direction(lastRow.obi || 0)],
    ["Room ngoại", lastRow.room != null ? count.format(lastRow.room) + " CP" : "—"],
    ["Số mốc phân kỳ", count.format(divCount) + " mốc"]
  ];
  statsContainer.replaceChildren(...stats.map(([label, val, dirClass]) => {
    const d = element("div");
    d.append(element("dt", label), element("dd", val, dirClass || ""));
    return d;
  }));

  renderDualChart(rawSymbolRows);
  renderCumulativeChart(rawSymbolRows);
  renderCvdChart(rawSymbolRows);

  const fundsContainer = $("modal-symbol-funds");
  fundsContainer.textContent = "Đang tải danh mục quỹ ngoại nắm giữ…";
  try {
    const res = await fetch("/api/holdings?" + new URLSearchParams({ symbol }));
    if (res.ok) {
      const holdings = await res.json();
      if (holdings.length) {
        fundsContainer.replaceChildren(element("h4", "Quỹ ngoại nắm giữ " + symbol + ":"));
        const ul = element("ul");
        holdings.forEach(h => {
          const li = element("li");
          const pct = h.portfolio_pct != null ? `${h.portfolio_pct}% danh mục` : "";
          const own = h.ownership_pct != null ? `${h.ownership_pct}% cổ phần` : "";
          const info = [pct, own].filter(Boolean).join(" · ");
          li.append(
            element("strong", h.name + ": "),
            document.createTextNode(info + " (ngày " + dayLabel(h.as_of) + ") · "),
            Object.assign(element("a", "Nguồn công bố"), { href: h.source, target: "_blank", rel: "noopener" })
          );
          ul.append(li);
        });
        fundsContainer.append(ul);
      } else {
        fundsContainer.replaceChildren(element("h4", "Chưa có quỹ ETF nào công bố nắm giữ " + symbol + " trong hệ thống."));
      }
    }
  } catch {
    fundsContainer.textContent = "Không tải được dữ liệu quỹ.";
  }

}

function exportCSV() {
  if (!chartData || !chartData.rows || !chartData.rows.length) return;
  const headers = [
    "Ngày", "Mã", "Sàn", "Mốc giờ", "Mua ngoại (₫)", "Bán ngoại (₫)", "Mua bán ròng (₫)",
    "Thanh khoản (₫)", "Tỷ trọng Ngoại (%)", "Lũy kế ròng (₫)", "Lệnh Cá voi (₫)", "Tỷ trọng Cá voi (%)",
    "Khớp chủ động Mua (CP)", "Khớp chủ động Bán (CP)", "Volume Delta (CP)", "CVD Lũy kế (CP)",
    "Độ lệch OBI (-1 đến 1)", "Tham gia ngoại FPR (%)", "Giá (₫)", "Biến động giá (%)",
    "Phản ứng giá", "Phân kỳ", "Room ngoại (CP)", "Cảnh báo quy tắc", "Điểm bất thường AI"
  ];
  const rows = chartData.rows.map(r => [
    r.day,
    r.symbol,
    r.board,
    r.slot,
    r.buy,
    r.sell,
    r.net,
    r.value,
    (r.ratio * 100).toFixed(2),
    r.cum_net ?? "",
    r.whale_val ?? 0,
    r.whale_ratio != null ? (r.whale_ratio * 100).toFixed(2) : "",
    r.buy_active ?? 0,
    r.sell_active ?? 0,
    r.delta ?? 0,
    r.cum_delta ?? 0,
    r.obi != null ? r.obi.toFixed(3) : "",
    r.fpr != null ? (r.fpr * 100).toFixed(2) : "",
    r.price ?? "",
    r.price_return != null ? (r.price_return * 100).toFixed(2) : "",
    `"${(r.reaction || "").replace(/"/g, '""')}"`,
    r.divergence || "",
    r.room ?? "",
    r.rule ? "1" : "0",
    r.ai ?? ""
  ]);
  const csvContent = "\uFEFF" + [headers.join(","), ...rows.map(e => e.join(","))].join("\r\n");
  const blob = new Blob([csvContent], { type: "text/csv;charset=utf-8;" });
  const url = URL.createObjectURL(blob);
  const link = document.createElement("a");
  link.setAttribute("href", url);
  link.setAttribute("download", `radar-flow-${chartData.day || "data"}.csv`);
  document.body.appendChild(link);
  link.click();
  document.body.removeChild(link);
}

function showDailyReport() {
  if (!chartData || !chartData.rows) return;
  const rows = chartData.rows;
  const day = chartData.day;
  const scope = chartData.scope?.label || "Thị trường";
  const source = chartData.source === "ssi" ? "SSI FastConnect" : "Mô phỏng";

  const symbolMap = new Map();
  for (const r of rows) {
    let s = symbolMap.get(r.symbol);
    if (!s) {
      s = { symbol: r.symbol, board: r.board, buy: 0, sell: 0, net: 0, value: 0, whale_val: 0, delta: 0, cum_delta: 0, obi: 0, divergences: [] };
      symbolMap.set(r.symbol, s);
    }
    s.buy += r.buy;
    s.sell += r.sell;
    s.net += r.net;
    s.value += r.value;
    s.whale_val += (r.whale_val || 0);
    s.delta += (r.delta || 0);
    s.cum_delta = r.cum_delta ?? s.delta;
    s.obi = r.obi ?? s.obi;
    if (r.divergence) s.divergences.push({ slot: r.slot, type: r.divergence, net: r.net, ret: r.price_return });
  }
  const symbols = Array.from(symbolMap.values());
  const totalNet = symbols.reduce((acc, s) => acc + s.net, 0);
  const totalBuy = symbols.reduce((acc, s) => acc + s.buy, 0);
  const totalSell = symbols.reduce((acc, s) => acc + s.sell, 0);
  const totalWhale = symbols.reduce((acc, s) => acc + s.whale_val, 0);
  const totalTurnover = symbols.reduce((acc, s) => acc + s.value, 0);
  const positiveSymbols = symbols.filter(s => s.net > 0).length;
  const breadthPct = symbols.length > 0 ? (positiveSymbols / symbols.length * 100).toFixed(1) : "0";

  const topBuy = [...symbols].sort((a, b) => b.net - a.net).slice(0, 5);
  const topSell = [...symbols].sort((a, b) => a.net - b.net).slice(0, 5);
  const topWhale = [...symbols].sort((a, b) => b.whale_val - a.whale_val).slice(0, 5);
  const topCvdBuy = [...symbols].sort((a, b) => b.cum_delta - a.cum_delta).slice(0, 5);
  const topCvdSell = [...symbols].sort((a, b) => a.cum_delta - b.cum_delta).slice(0, 5);

  const bullishDivergences = [];
  const bearishDivergences = [];
  for (const s of symbols) {
    for (const d of s.divergences) {
      if (d.type === "BULLISH_ABSORPTION") bullishDivergences.push({ symbol: s.symbol, ...d });
      if (d.type === "BEARISH_DISTRIBUTION") bearishDivergences.push({ symbol: s.symbol, ...d });
    }
  }

  let md = `# BÁO CÁO PHÂN TÍCH ORDER FLOW & DÒNG TIỀN KHỐI NGOẠI\n`;
  md += `**Phiên giao dịch:** ${dayLabel(day)} | **Phạm vi:** ${scope} | **Nguồn dữ liệu:** ${source}\n\n`;
  md += `## 1. TỔNG QUAN PHIÊN\n`;
  md += `- **Tổng mua ngoại:** ${money(totalBuy).replace(/^\+/, "")}\n`;
  md += `- **Tổng bán ngoại:** ${money(totalSell).replace(/^\+/, "")}\n`;
  md += `- **Mua bán ròng:** ${money(totalNet)}\n`;
  md += `- **Độ rộng dòng tiền:** ${positiveSymbols}/${symbols.length} mã mua ròng (${breadthPct}%)\n`;
  md += `- **Lệnh lớn toàn thị trường (≥ 500tr, không phải riêng khối ngoại):** ${money(totalWhale)} (${((totalWhale / (totalTurnover || 1)) * 100).toFixed(1)}% GTGD toàn phiên)\n\n`;

  md += `## 2. TOP 5 MUA RÒNG KHỐI NGOẠI\n`;
  topBuy.forEach((s, i) => {
    md += `${i + 1}. **${s.symbol}** (${s.board}): ${money(s.net)} (Tỷ trọng: ${(s.net / (s.value || 1) * 100).toFixed(1)}%)\n`;
  });
  md += `\n## 3. TOP 5 BÁN RÒNG KHỐI NGOẠI\n`;
  topSell.forEach((s, i) => {
    md += `${i + 1}. **${s.symbol}** (${s.board}): ${money(s.net)} (Tỷ trọng: ${(s.net / (s.value || 1) * 100).toFixed(1)}%)\n`;
  });

  md += `\n## 4. TOP DÒNG TIỀN CÁ VOI (TRADE SIZE CLUSTERING ≥ 500 TRIỆU ₫)\n`;
  topWhale.forEach((s, i) => {
    md += `${i + 1}. **${s.symbol}**: ${money(s.whale_val)} (Chiếm ${(s.whale_val / (s.value || 1) * 100).toFixed(1)}% GTGD)\n`;
  });

  md += `\n## 5. CUMULATIVE VOLUME DELTA (CVD - LỰC KHỚP CHỦ ĐỘNG QUA TICK RULE)\n`;
  md += `### 🟢 Lực mua chủ động áp đảo (CVD > 0):\n`;
  topCvdBuy.forEach(s => {
    const obiStr = s.obi != null ? ` | OBI: ${(s.obi > 0 ? "+" : "") + (s.obi * 100).toFixed(0)}%` : "";
    md += `- **${s.symbol}**: ${(s.cum_delta > 0 ? "+" : "") + count.format(s.cum_delta)} CP${obiStr}\n`;
  });
  md += `### 🔴 Lực bán chủ động ép giá (CVD < 0):\n`;
  topCvdSell.forEach(s => {
    const obiStr = s.obi != null ? ` | OBI: ${(s.obi > 0 ? "+" : "") + (s.obi * 100).toFixed(0)}%` : "";
    md += `- **${s.symbol}**: ${count.format(s.cum_delta)} CP${obiStr}\n`;
  });

  if (bullishDivergences.length || bearishDivergences.length) {
    md += `\n## 6. TÍN HIỆU PHÂN KỲ DÒNG TIỀN - HẤP THỤ & PHÂN PHỐI\n`;
    if (bullishDivergences.length) {
      md += `### 🟢 Hấp thụ gom hàng (Ngoại mua mạnh khi giá giảm/đi ngang):\n`;
      bullishDivergences.slice(0, 8).forEach(d => {
        md += `- **${d.symbol}** tại ${d.slot}: Mua ròng ${money(d.net)} (${percent.format(d.ret)})\n`;
      });
    }
    if (bearishDivergences.length) {
      md += `### 🔴 Phân phối kéo xả (Ngoại bán mạnh khi giá tăng):\n`;
      bearishDivergences.slice(0, 8).forEach(d => {
        md += `- **${d.symbol}** tại ${d.slot}: Bán ròng ${money(d.net)} (${percent.format(d.ret)})\n`;
      });
    }
  }

  const events = chartData.etf_events || [];
  if (events.length) {
    md += `\n## 7. SỰ KIỆN TÁI CƠ CẤU ETF\n`;
    events.forEach(e => {
      md += `- ${e.name}\n`;
    });
  }
  $("report-content").textContent = md;
  $("modal-report").showModal();
}

function copyReportMarkdown() {
  const content = $("report-content").textContent;
  navigator.clipboard.writeText(content).then(() => {
    const feedback = $("report-copy-feedback");
    feedback.hidden = false;
    setTimeout(() => { feedback.hidden = true; }, 2500);
  });
}

// An explicit choice of SSI FastConnect shows the real state (including its empty states); only the
// automatic first load falls back to the labelled sample session.
let sourceChosen = false;
$("source").addEventListener("change", () => { sourceChosen = true; pinnedDay = null; refresh(); });
$("scope").addEventListener("change", () => { liveScope = $("scope").value; refresh(); });
$("day").addEventListener("change", () => {
  pinnedDay = $("day").value === data.days[0] ? null : $("day").value;
  refresh();
});
$("slot").addEventListener("change", () => { stop(); activeSlot = $("slot").value; render(true); });
$("method").addEventListener("change", alerts);
$("exclude-noise").addEventListener("change", () => refresh());
$("play").addEventListener("click", play);
$("analysis-preview").addEventListener("click", togglePreview);
$("holdings-form").addEventListener("submit", lookupHoldings);
lookupHoldings();
function updateHeatMode(mode) {
  heatMode = mode;
  $("heat-mode-foreign")?.classList.toggle("active", mode === "foreign");
  $("heat-mode-cvd")?.classList.toggle("active", mode === "cvd");
  const caption = $("heat-caption");
  if (caption) {
    caption.textContent = mode === "cvd"
      ? "Áp lực khớp lệnh thị trường (CVD Δ / Tổng KL)"
      : "Mua bán ròng / giá trị khớp lệnh (%)";
  }
  const sellLabel = $("heat-legend")?.querySelector(".scale-sell");
  const buyLabel = $("heat-legend")?.querySelector(".scale-buy");
  const ticks = $("heat-legend")?.querySelector(".scale-ticks");
  if (sellLabel && buyLabel && ticks) {
    if (mode === "cvd") {
      sellLabel.textContent = "Bán chủ động";
      buyLabel.textContent = "Mua chủ động";
      ticks.innerHTML = "<span>≤ −15% KL</span><span>0</span><span>≥ +15% KL</span>";
    } else {
      sellLabel.textContent = "Bán ròng";
      buyLabel.textContent = "Mua ròng";
      ticks.innerHTML = "<span>≤ −20%</span><span>0%</span><span>≥ +20%</span>";
    }
  }
  heatmap(false);
}

$("heat-mode-foreign")?.addEventListener("click", () => updateHeatMode("foreign"));
$("heat-mode-cvd")?.addEventListener("click", () => updateHeatMode("cvd"));

$("heat-prev").addEventListener("click", () => { heatPage--; heatmap(false); });
$("heat-next").addEventListener("click", () => { heatPage++; heatmap(false); });

// Enhanced Listeners
$("timeframe").addEventListener("change", () => renderAnalysis(true));
$("watchlist-filter").addEventListener("change", () => renderAnalysis(true));

$("btn-edit-watchlist").addEventListener("click", () => {
  $("watchlist-input").value = getWatchlist().join(", ");
  $("modal-watchlist").showModal();
});
$("btn-close-watchlist").addEventListener("click", () => $("modal-watchlist").close());
$("btn-save-watchlist").addEventListener("click", () => {
  const text = $("watchlist-input").value;
  const symbols = text.split(",").map(s => s.trim().toUpperCase()).filter(Boolean);
  if (symbols.length) setWatchlist(symbols);
  $("modal-watchlist").close();
  if ($("watchlist-filter").value === "custom") renderAnalysis(true);
});
document.querySelectorAll(".btn-preset").forEach(btn => {
  btn.addEventListener("click", () => {
    $("watchlist-input").value = btn.dataset.preset;
  });
});

$("btn-export-csv").addEventListener("click", exportCSV);
$("btn-daily-report").addEventListener("click", showDailyReport);
$("btn-close-report").addEventListener("click", () => $("modal-report").close());
$("btn-copy-report").addEventListener("click", copyReportMarkdown);
$("btn-close-symbol").addEventListener("click", () => setView("session"));
$("dashboard-nav").addEventListener("click", event => {
  const button = event.target.closest("button[data-view]");
  if (button) setView(button.dataset.view);
});
$("overview-demo").addEventListener("click", () => {
  setView("session");
  if (data?.source !== "demo") {
    $("source").value = "demo";
    pinnedDay = null;
    refresh();
  }
});
$("symbol-open").addEventListener("click", () => openSymbolModal($("symbol-picker").value));
$("symbol-charts-target").append($("modal-symbol"));
initEventsUI();
initMonitorUI();
initMarketStudy();

setInterval(() => { if ($("source").value === "ssi" && !timer) refresh(true); }, 30000);
if (new URLSearchParams(window.location.search).get("source") === "demo") $("source").value = "demo";
refresh();
