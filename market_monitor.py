"""Market-wide tick-pressure monitoring. No investor identity or causal claim is inferred."""
from collections import defaultdict
from bisect import bisect_right
from datetime import datetime, timedelta
from math import isfinite
from statistics import median
import json
import re
from urllib.parse import urlsplit

from radar import VN, BLOCKS

VERSION = "market-pressure-2"
SCHEMA = """
CREATE TABLE IF NOT EXISTS market_samples (
 cutoff TEXT NOT NULL, board TEXT NOT NULL, symbol TEXT NOT NULL, at TEXT NOT NULL,
 segment TEXT NOT NULL, price REAL NOT NULL, turnover INTEGER NOT NULL,
 buy_value INTEGER NOT NULL, sell_value INTEGER NOT NULL, large_value INTEGER NOT NULL,
 PRIMARY KEY(cutoff, board, symbol)
);
CREATE TABLE IF NOT EXISTS monitor_preferences (
 id INTEGER PRIMARY KEY CHECK(id=1), symbols TEXT NOT NULL, min_net REAL NOT NULL,
 min_ratio REAL NOT NULL, min_coverage REAL NOT NULL, enabled INTEGER NOT NULL,
 revision INTEGER NOT NULL, updated_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS market_notifications (
 day TEXT NOT NULL, board TEXT NOT NULL, symbol TEXT NOT NULL, slot TEXT NOT NULL,
 version TEXT NOT NULL, at TEXT NOT NULL, direction INTEGER NOT NULL DEFAULT 0,
 PRIMARY KEY(day,board,symbol,slot,version)
);
CREATE TABLE IF NOT EXISTS ssi_context (
 symbol TEXT NOT NULL, tool TEXT NOT NULL, fetched_at TEXT NOT NULL, payload TEXT NOT NULL,
 PRIMARY KEY(symbol,tool)
);
CREATE TABLE IF NOT EXISTS market_windows (
 day TEXT NOT NULL, board TEXT NOT NULL, symbol TEXT NOT NULL, slot TEXT NOT NULL,
 version TEXT NOT NULL, observed TEXT NOT NULL, payload TEXT NOT NULL, updated_at TEXT NOT NULL,
 PRIMARY KEY(day,board,symbol,slot,version)
);
CREATE INDEX IF NOT EXISTS market_windows_history ON market_windows(version,board,symbol,slot,day);
CREATE TABLE IF NOT EXISTS market_archive_runs (
 day TEXT NOT NULL, board TEXT NOT NULL, version TEXT NOT NULL, last_at TEXT NOT NULL,
 PRIMARY KEY(day,board,version)
);
CREATE TABLE IF NOT EXISTS market_events (
 id TEXT PRIMARY KEY, day TEXT NOT NULL, board TEXT NOT NULL, symbol TEXT NOT NULL,
 slot TEXT NOT NULL, version TEXT NOT NULL, detected_at TEXT NOT NULL,
 retrospective INTEGER NOT NULL, evidence TEXT NOT NULL, source TEXT NOT NULL DEFAULT 'ssi'
);
CREATE INDEX IF NOT EXISTS market_events_day ON market_events(day,board,symbol);
CREATE TABLE IF NOT EXISTS market_outcomes (
 event_id TEXT NOT NULL REFERENCES market_events(id), horizon TEXT NOT NULL,
 status TEXT NOT NULL, target_at TEXT, price REAL, raw_return REAL,
 directed_return REAL, control_return REAL, controls INTEGER NOT NULL,
 evaluated_at TEXT NOT NULL, PRIMARY KEY(event_id,horizon)
);
CREATE TABLE IF NOT EXISTS trading_sessions (
 board TEXT NOT NULL, day TEXT NOT NULL, status TEXT NOT NULL CHECK(status IN ('open','closed')),
 source TEXT NOT NULL, PRIMARY KEY(board,day)
);
CREATE TABLE IF NOT EXISTS session_observations (
 board TEXT NOT NULL, day TEXT NOT NULL, source TEXT NOT NULL, PRIMARY KEY(board,day)
);
CREATE TABLE IF NOT EXISTS trading_session_audit (
 id INTEGER PRIMARY KEY, board TEXT NOT NULL, day TEXT NOT NULL,
 old_value TEXT, new_value TEXT NOT NULL, changed_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS market_outcome_audit (
 id INTEGER PRIMARY KEY, event_id TEXT NOT NULL, horizon TEXT NOT NULL,
 previous_value TEXT NOT NULL, changed_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS market_quality (
 day TEXT NOT NULL, board TEXT NOT NULL, symbol TEXT NOT NULL, kind TEXT NOT NULL,
 detail TEXT NOT NULL, updated_at TEXT NOT NULL, PRIMARY KEY(day,board,symbol,kind)
);
"""


class PreferenceConflict(ValueError):
    pass


def init_store(db):
    db.executescript(SCHEMA)


def preferences(db):
    row = db.execute("SELECT * FROM monitor_preferences WHERE id=1").fetchone()
    if not row:
        return dict(symbols=[], min_net=1e9, min_ratio=.2, min_coverage=.6, enabled=False, revision=0, updated_at=None)
    result = dict(row); result.pop("id")
    result["symbols"] = json.loads(result["symbols"]); result["enabled"] = bool(result["enabled"])
    return result


def save_preferences(db, body):
    required = {"symbols", "min_net", "min_ratio", "min_coverage", "enabled", "revision"}
    if not isinstance(body, dict) or set(body) != required:
        raise ValueError("Cấu hình theo dõi không hợp lệ.")
    symbols = body["symbols"]
    if not isinstance(symbols, list) or len(symbols) > 100 or any(
            not isinstance(s, str) or not re.fullmatch(r"[A-Z0-9]{1,12}", s) for s in symbols):
        raise ValueError("Tối đa 100 mã cổ phiếu hợp lệ.")
    from market_store import catalog_stocks
    known = {symbol for _, symbol in catalog_stocks(db)}
    if set(symbols) - known:
        raise ValueError("Mã không có trong danh mục cổ phiếu SSI đã lưu.")
    limits = {"min_net": (1e6, 1e14), "min_ratio": (.01, 1), "min_coverage": (.5, 1)}
    for key, (low, high) in limits.items():
        value = body[key]
        if type(value) not in (int, float) or not isfinite(value) or not low <= value <= high:
            raise ValueError("Ngưỡng cảnh báo không hợp lệ.")
    if type(body["enabled"]) is not bool or type(body["revision"]) is not int:
        raise ValueError("Trạng thái không hợp lệ.")
    db.execute("BEGIN IMMEDIATE")
    current = preferences(db)
    if current["revision"] != body["revision"]:
        raise PreferenceConflict("Danh mục đã đổi ở phiên khác. Hãy tải lại trước khi lưu.")
    db.execute("INSERT OR REPLACE INTO monitor_preferences VALUES (1,?,?,?,?,?,?,?)",
        (json.dumps(sorted(set(symbols))), body["min_net"], body["min_ratio"], body["min_coverage"],
         int(body["enabled"]), current["revision"] + 1, datetime.now(VN).isoformat()))
    return preferences(db)


def save_samples(db, pending):
    pending = list(pending)
    db.executemany("""INSERT INTO market_samples VALUES (?,?,?,?,?,?,?,?,?,?)
        ON CONFLICT(cutoff,board,symbol) DO UPDATE SET at=excluded.at,segment=excluded.segment,
        price=excluded.price,turnover=excluded.turnover,buy_value=excluded.buy_value,
        sell_value=excluded.sell_value,large_value=excluded.large_value WHERE excluded.at>=market_samples.at""", pending)
    db.executemany("INSERT OR IGNORE INTO session_observations VALUES (?,?,'SSI market samples')",
                   sorted({(row[1], row[0][:10]) for row in pending}))


def monitor_times(day, board):
    for opening, closing in BLOCKS[board]:
        start=datetime.combine(day, opening, VN); close=datetime.combine(day,closing,VN)
        end=start+timedelta(minutes=5)
        while end<=close:
            yield end-timedelta(minutes=5),end
            end+=timedelta(minutes=1)


def windows(samples, as_of=None):
    groups = defaultdict(list)
    for sample in samples:
        groups[sample["at"][:10], sample["board"], sample["symbol"]].append(dict(sample))
    result = []
    for (day, board, symbol), series in groups.items():
        series.sort(key=lambda r:r["at"])
        times=[datetime.fromisoformat(r["at"]) for r in series]
        for start, end in monitor_times(datetime.fromisoformat(day).date(), board):
            if as_of and end > as_of:
                continue
            i=bisect_right(times,start)-1;j=bisect_right(times,end)-1
            if i<0 or j<=i:
                continue
            left,right=series[i],series[j]
            age = start-datetime.fromisoformat(left["at"])
            if age>timedelta(seconds=90) or end-times[j]>timedelta(seconds=90):
                continue
            between=series[i:j+1]
            fields=("turnover","buy_value","sell_value","large_value")
            if any(a["segment"]!=b["segment"] or any(b[k]<a[k] for k in fields) for a,b in zip(between,between[1:])):
                continue
            amounts={k:right[k]-left[k] for k in fields}
            value=amounts["turnover"]; buy=amounts["buy_value"]; sell=amounts["sell_value"]
            if value<=0 or buy+sell>value or not all(isfinite(r["price"]) and r["price"]>0 for r in (left,right)):
                continue
            result.append(dict(day=day, board=board, symbol=symbol, slot=end.strftime("%H:%M"),
                segment=right["segment"],
                minutes=5,
                observed=right["at"], price=right["price"], price_return=right["price"]/left["price"]-1,
                turnover=value, buy_pressure=buy, sell_pressure=sell, pressure=buy-sell,
                pressure_ratio=(buy-sell)/value, coverage=(buy+sell)/value, large_value=amounts["large_value"]))
    result.sort(key=lambda r:(r["day"],r["slot"],r["symbol"]))
    history=defaultdict(list)
    for r in result:
        prior=history[r["board"],r["symbol"],r["slot"]][-60:]
        r["history"]=len(prior)
        r["relative_turnover"]=r["turnover"]/median(prior) if len(prior)>=20 else None
        history[r["board"],r["symbol"],r["slot"]].append(r["turnover"])
    return result


def stored_windows(db, now=None, day=None, symbol=None):
    """Windows for the latest 20 minutes of ``day``; ``symbol`` limits the work to one instrument."""
    ceiling = now.isoformat() if now else "9999"
    latest = db.execute("SELECT MAX(cutoff) FROM market_samples WHERE (? IS NULL OR substr(cutoff,1,10)=?)"
                        " AND (? IS NULL OR symbol=?) AND cutoff<=?", (day, day, symbol, symbol, ceiling)).fetchone()[0]
    if not latest:
        return []
    # Live monitor only needs the last 20 minutes. Full raw observations remain in SQLite.
    earliest = (datetime.fromisoformat(latest) - timedelta(minutes=20)).isoformat()
    rows = windows(db.execute("SELECT * FROM market_samples WHERE cutoff>=? AND cutoff<=?"
                              " AND (? IS NULL OR symbol=?) ORDER BY at", (earliest, latest, symbol, symbol)), now)
    from market_history import apply_baselines
    return apply_baselines(db, rows)


def urgent(row, prefs):
    return row["coverage"]>=prefs["min_coverage"] and abs(row["pressure"])>=prefs["min_net"] and abs(row["pressure_ratio"])>=prefs["min_ratio"]


def simulated_windows(rows):
    # Explicitly illustrative: the old demo has classified shares, not monetary tick counters.
    out=[]
    for r in rows:
        buy=r.get("buy_active",0)*r["price"];sell=r.get("sell_active",0)*r["price"]
        factor=min(1,r["value"]/max(1,buy+sell));buy*=factor;sell*=factor
        out.append(dict(day=r["day"],board=r["board"],symbol=r["symbol"],slot=r["slot"],
            minutes=15,
            observed=r.get("observed"),price=r["price"],price_return=r["price_return"],turnover=r["value"],
            buy_pressure=buy,sell_pressure=sell,pressure=buy-sell,pressure_ratio=(buy-sell)/r["value"],
            coverage=(buy+sell)/r["value"],large_value=r.get("whale_val",0),relative_turnover=r.get("relative_value"),history=r.get("history",0)))
    return out


def view(db, rows, day, source):
    prefs=preferences(db);session=[r for r in rows if r["day"]==day]
    latest={}
    for r in session:
        if (r["board"],r["symbol"]) not in latest or latest[r["board"],r["symbol"]]["slot"]<r["slot"]:
            latest[r["board"],r["symbol"]]=r
    latest_alerts={}
    for r in session:
        key=r["board"],r["symbol"]
        if urgent(r,prefs) and (key not in latest_alerts or latest_alerts[key]["slot"]<r["slot"]):
            latest_alerts[key]=r
    alerts=sorted([dict(r,watched=r["symbol"] in prefs["symbols"]) for r in latest_alerts.values()],
        key=lambda r:(-int(r["watched"]),-abs(r["pressure"])))[:100]
    catalog=[dict(r) for r in db.execute("SELECT board,symbol,name FROM securities WHERE stock_type='Stock' "
        "AND as_of=(SELECT as_of FROM market_sync WHERE name='catalog') ORDER BY symbol")]
    if source == "demo" and not catalog:
        catalog = [dict(board=board,symbol=symbol,name="Mô phỏng tích hợp")
                   for board,symbol in sorted({(r["board"],r["symbol"]) for r in session})]
    event_ids = {(r["board"],r["symbol"]):r["id"] for r in db.execute(
        "SELECT id,board,symbol FROM market_events WHERE day=? AND source=? ORDER BY slot,id",
        (day, "synthetic" if source == "demo" else "ssi"))}
    stocks = [dict(r, event_id=event_ids.get(key)) for key,r in latest.items()]
    return dict(version=VERSION, source=source,day=day,stocks=stocks,alerts=alerts,
        preferences=prefs,catalog=catalog,valid_windows=len(session),
        definition="Áp lực mua/bán ước lượng bằng tick rule trên toàn thị trường; không phải tiền ròng vào doanh nghiệp.")


def stock_report(db, symbol, monitor, explain=False):
    current=next((r for r in monitor["stocks"] if r["symbol"]==symbol),None)
    daily=db.execute("SELECT day,payload FROM daily_summaries WHERE symbol=? AND day<=? ORDER BY day DESC LIMIT 1",
        (symbol,monitor.get("day") or "9999")).fetchone()
    raw=json.loads(daily["payload"]) if daily else {}
    context=[dict(r) for r in db.execute("SELECT tool,fetched_at,payload FROM ssi_context WHERE symbol=? AND tool IN ('fundamental_list_financial_ratios','fundamental_list_income_summary','fundamental_list_cash_flow_summary')",(symbol,))]
    # Context remains source evidence. No causal or financial inference is made from an unverified schema.
    for item in context:item["payload"]=json.loads(item["payload"])
    # A later fetch is not proof financial data was available during a historical session.
    selected_day=monitor.get("day")
    historical=selected_day and selected_day<datetime.now(VN).date().isoformat()
    financial_context=[item for item in context if not historical or item["fetched_at"][:10]<=selected_day]
    fundamentals=financial_observations(financial_context)
    late_financial=any(item["tool"].startswith("fundamental_") and item not in financial_context for item in context)
    report=dict(symbol=symbol,source=monitor["source"],day=monitor.get("day"),current=current,
        daily={"day":daily["day"],"close":raw.get("close"),"matched_value":raw.get("totalMatchValue")} if daily else None,
        indicator_changes=[
            {"indicator":"Giá / thanh khoản / áp lực giao dịch","driver":"Giao dịch quan sát được; chưa chứng minh quan hệ nhân quả"},
            {"indicator":"P/E, P/B, vốn hóa","driver":"Có thể thay đổi theo giá nếu EPS, giá trị sổ sách và số cổ phiếu giữ nguyên; chưa tính khi thiếu mẫu số SSI"},
            {"indicator":"Doanh thu, lợi nhuận, ROE, nợ, dòng tiền kinh doanh","driver":"Thay đổi theo báo cáo doanh nghiệp; không thay đổi chỉ vì mua/bán cổ phiếu trên sàn"}],
        context=financial_context,fundamentals=fundamentals,
        assessment=fundamentals["assessment"],
        context_note="Có BCTC lấy sau phiên đang xem; không dùng làm nhận định tại thời điểm lịch sử." if late_financial else "")
    if monitor["source"]=="demo":
        report["context"]=[]
        report["fundamentals"]={"observations":[],"note":"Mô phỏng không dùng BCTC thật làm bằng chứng.","assessment":"Mô phỏng chỉ kiểm thử áp lực giao dịch."}
        report["assessment"]="Dữ liệu giao dịch mô phỏng không tạo thành nhận định đầu tư cho doanh nghiệp thật."
    return report


def json_records(payload):
    """Only parse JSON source data; prose, headlines and embedded instructions are not facts."""
    if isinstance(payload,list):
        for item in payload:yield from json_records(item)
    elif isinstance(payload,dict):
        yield payload
        for value in payload.values():
            if isinstance(value,(dict,list)):yield from json_records(value)
        if payload.get("type")=="text" and isinstance(payload.get("text"),str):
            try:yield from json_records(json.loads(payload["text"]))
            except (ValueError,TypeError):pass


def financial_observations(context):
    fields={"pe":"P/E", "pb":"P/B", "eps":"EPS", "roe":"ROE", "roa":"ROA",
        "bookvalue":"Giá trị sổ sách/CP", "debttoequity":"Nợ/vốn chủ",
        "revenue":"Doanh thu", "profitaftertax":"Lợi nhuận sau thuế",
        "netprofit":"Lợi nhuận ròng", "operatingcashflow":"Dòng tiền kinh doanh"}
    observations=[]
    for item in context:
        if not item["tool"].startswith("fundamental_"):continue
        for record in json_records(item["payload"]):
            normalized={re.sub(r"[^a-z0-9]","",str(k).lower()):v for k,v in record.items()}
            year=normalized.get("yearreport");period=normalized.get("lengthreport")
            if year is None or period is None:continue # no guessing which period a value belongs to
            values={}
            for key,label in fields.items():
                value=normalized.get(key)
                if type(value) in (int,float) and isfinite(value):values[label]=value
                elif isinstance(value,str):
                    try:
                        parsed=float(value)
                        if isfinite(parsed):values[label]=parsed
                    except ValueError:pass
            if values:observations.append({"tool":item["tool"],"year":str(year),"period":str(period),"values":values,"fetched_at":item["fetched_at"]})
    assessment="Chưa đủ bằng chứng để đưa ra nhận định đầu tư cơ bản. Cần BCTC/định giá, tin SSI có thời điểm và kiểm tra rủi ro."
    if observations:
        assessment="Đã có chỉ số SSI theo kỳ. Cần đối chiếu đơn vị, đặc thù ngành và ngày công bố trước khi kết luận định giá; chưa phát sinh khuyến nghị mua/bán tự động."
        by_period=defaultdict(lambda:defaultdict(set))
        for item in observations:
            for key,value in item["values"].items():by_period[item["year"],item["period"]][key].add(value)
        # A risk observation needs both figures from the very same reporting period.
        def period_end(period):
            return (int(period[0]) if period[0].isdigit() else -1,
                    {"1":3,"2":6,"3":9,"4":12,"5":12,"6":6,"9":9,"12":12}.get(period[1],-1))
        latest_end=max(map(period_end,by_period),default=None)
        for period,candidates in by_period.items():
            if period_end(period)!=latest_end:continue
            values={key:next(iter(value)) for key,value in candidates.items() if len(value)==1}
            profit=values.get("Lợi nhuận sau thuế",values.get("Lợi nhuận ròng"));cash=values.get("Dòng tiền kinh doanh")
            if profit is not None and cash is not None and profit>0 and cash<0:
                assessment="Lợi nhuận dương nhưng dòng tiền kinh doanh âm trong cùng kỳ "+"/".join(period)+". Cần kiểm tra phải thu, tồn kho và chất lượng lợi nhuận; áp lực mua cổ phiếu không xóa rủi ro này. Chưa đủ cơ sở khuyến nghị mua/bán."
    changes=[]
    lookup={}
    for item in observations:
        if not item["year"].isdigit():continue
        for label,value in item["values"].items():
            lookup.setdefault((item["tool"],label,int(item["year"]),item["period"]),set()).add(value)
    for (tool,label,year,period),current in sorted(lookup.items(),key=lambda pair:-pair[0][2]):
        previous=lookup.get((tool,label,year-1,period))
        if len(current)!=1 or not previous or len(previous)!=1:continue
        a=next(iter(current));b=next(iter(previous))
        changes.append(dict(indicator=label,year=year,period=period,current=a,previous=b,delta=a-b,
            change_ratio=a/b-1 if b>0 else None,
            driver="Giá và mẫu số BCTC đều có thể tác động; chưa tách được đóng góp" if label in {"P/E","P/B"}
                   else "Thay đổi dữ liệu doanh nghiệp/đặc thù chỉ số theo kỳ; không quy cho áp lực mua/bán cổ phiếu"))
    return {"observations":observations,"changes":changes,"assessment":assessment,
        "note":"Số liệu theo nhãn kỳ SSI, không tự quy 6/9 tháng thành quý, không quy ROE/ROA thành xác suất. Giá trị 0 có thể không áp dụng cho ngành; chưa xác minh đơn vị và ngày công bố thì không tính lại P/E/P/B."}


def news_observations(context, event_at):
    items=[];seen=set()
    for item in context:
        if item["tool"]!="marketdata_list_company_news":continue
        for record in json_records(item["payload"]):
            fields={re.sub(r"[^a-z0-9]","",str(k).lower()):v for k,v in record.items()}
            title=fields.get("title",fields.get("newstitle"));published=fields.get("publisheddate",fields.get("publishdate"))
            if not isinstance(title,str) or not title.strip() or title in seen:continue
            seen.add(title);timing="unknown";stamp=None
            if isinstance(published,str) and re.search(r"[T ]\d{2}:\d{2}",published):
                try:
                    at=datetime.fromisoformat(published.replace("Z","+00:00"))
                    if at.tzinfo is None:at=at.replace(tzinfo=VN)
                    stamp=at.isoformat()
                    if event_at:
                        event=datetime.fromisoformat(event_at)
                        elapsed=(event-at).total_seconds()
                        timing="before_event" if 0<=elapsed<=86400 else "after_event" if elapsed<0 else "older_context"
                except (ValueError,TypeError):pass
            link=fields.get("url",fields.get("sourceurl"));valid=False
            if isinstance(link,str):
                try:
                    u=urlsplit(link);valid=u.scheme=="https" and bool(u.hostname) and not u.username and not u.password
                except ValueError:valid=False
            items.append({"title":title[:500],"published_at":stamp,"timing":timing,"source":"SSI MCP",
                "url":link if valid else None,"fetched_at":item["fetched_at"]})
    return items[:20]
