"""Read-only SSI MCP enrichment. FastConnect credentials are never reused for MCP OAuth."""
import json
import os
from datetime import datetime
from urllib.error import HTTPError
from urllib.request import Request, build_opener

from radar import VN, load_env
from ssi import NoRedirect

URL = "https://mcp.ssi.com.vn/mcp"
DOCS = "https://mcp.ssi.com.vn/docs/en/ket-noi/"
TOOLS = {
    "fundamental_list_financial_ratios": lambda s: {"symbol":s},
    "fundamental_list_income_summary": lambda s: {"symbol":s,"range":"1y"},
    "fundamental_list_cash_flow_summary": lambda s: {"symbol":s,"range":"1y"},
    "marketdata_list_company_news": lambda s: {"symbol":s,"range":"1w","language":"VN","pageSize":10},
    "research_get_ssi100_stock_recommendation": lambda s: {"symbol":s},
}


class Client:
    def __init__(self, token):
        self.token=token;self.session=None;self.counter=0

    def rpc(self, method, params=None, notification=False):
        self.counter+=1
        body={"jsonrpc":"2.0","method":method}
        if not notification:body["id"]=self.counter
        if params is not None:body["params"]=params
        headers={"Authorization":"Bearer "+self.token,"Content-Type":"application/json",
                 "Accept":"application/json, text/event-stream","MCP-Protocol-Version":"2025-03-26"}
        if self.session:headers["Mcp-Session-Id"]=self.session
        request=Request(URL,data=json.dumps(body).encode(),headers=headers)
        with build_opener(NoRedirect()).open(request,timeout=20) as response:
            self.session=response.headers.get("Mcp-Session-Id",self.session)
            if notification:return None
            if response.headers.get("Content-Type","").startswith("text/event-stream"):
                size=0;lines=[]
                while True:
                    raw=response.readline(2_000_001-size)
                    size+=len(raw)
                    if size>2_000_000:raise ValueError("SSI MCP response too large")
                    line=raw.decode("utf-8").rstrip("\r\n")
                    if not line:
                        if lines:
                            event=json.loads("\n".join(lines));lines=[]
                            messages=event if isinstance(event,list) else [event]
                            for message in messages:
                                if isinstance(message,dict) and message.get("id")==self.counter:
                                    return self.result(message)
                        if not raw:break
                    elif line.startswith("data:"):lines.append(line[5:].lstrip(" "))
                raise ValueError("SSI MCP stream ended without a matching response")
            raw=response.read(2_000_001)
            if len(raw)>2_000_000:raise ValueError("SSI MCP response too large")
            result=json.loads(raw.decode("utf-8"))
            return self.result(result)

    def result(self, message):
        if not isinstance(message,dict) or message.get("id")!=self.counter or message.get("error") or "result" not in message:
            raise ValueError("SSI MCP rejected operation or mismatched response")
        return message["result"]

    def initialize(self):
        result=self.rpc("initialize",{"protocolVersion":"2025-03-26","capabilities":{},
            "clientInfo":{"name":"Radar","version":"market-pressure-1"}})
        self.rpc("notifications/initialized",notification=True)
        return result


def fetch_context(db, symbol):
    load_env()
    token=os.getenv("SSI_MCP_ACCESS_TOKEN","").strip()
    if not token:
        return {"status":"requires_ssi_login","message":"Cần kết nối SSI MCP bằng đăng nhập SSI. FastConnect API key/secret không thay thế quyền này.","docs":DOCS}
    client=Client(token)
    try:
        client.initialize()
        listing=client.rpc("tools/list")
        if not isinstance(listing,dict) or not isinstance(listing.get("tools"),list):
            raise ValueError("SSI MCP returned an invalid tool list")
        available={t["name"] for t in listing["tools"] if isinstance(t,dict) and isinstance(t.get("name"),str)}
        results=[];pending=[]
        for tool,arguments in TOOLS.items():
            if tool not in available:
                results.append({"tool":tool,"status":"unavailable"});continue
            try:
                response=client.rpc("tools/call",{"name":tool,"arguments":arguments(symbol)})
                if not isinstance(response,dict):raise ValueError("SSI MCP returned an invalid tool result")
            except (OSError,ValueError,TypeError,KeyError):
                results.append({"tool":tool,"status":"source_error"});continue
            if response.get("isError"):
                results.append({"tool":tool,"status":"source_error"});continue
            pending.append((symbol,tool,datetime.now(VN).isoformat(),json.dumps(response,ensure_ascii=False,allow_nan=False)))
            results.append({"tool":tool,"status":"fetched"})
        # No SQLite write transaction may span an external request: the collector needs this DB.
        if pending:db.executemany("INSERT OR REPLACE INTO ssi_context VALUES (?,?,?,?)",pending)
        fetched=any(item["status"]=="fetched" for item in results)
        return {"status":"updated" if fetched else "source_error","results":results,"docs":DOCS,
                "message":"Đã lấy bằng chứng SSI; xem từng nguồn và kỳ trước khi kết luận." if fetched else "SSI MCP chưa trả dữ liệu đọc được cho mã này. Không suy diễn thành không có tin."}
    except HTTPError as error:
        return {"status":"requires_ssi_login" if error.code in (401,403) else "source_error",
                "message":"SSI MCP chưa cho phép truy cập hoặc token đã hết hạn.","docs":DOCS}
    except (OSError, ValueError, KeyError, TypeError):
        return {"status":"source_error","message":"Không đọc được SSI MCP. Không kết luận thiếu tin hoặc nguyên nhân khi truy vấn lỗi.","docs":DOCS}
