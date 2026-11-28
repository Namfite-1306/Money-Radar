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
            raw=response.read(2_000_001)
            if len(raw)>2_000_000:raise ValueError("SSI MCP response too large")
            if notification:return None
            text=raw.decode("utf-8")
            if response.headers.get("Content-Type","").startswith("text/event-stream"):
                messages=[json.loads(line[5:].strip()) for line in text.splitlines() if line.startswith("data:")]
                result=next((m for m in messages if m.get("id")==self.counter),{})
            else:result=json.loads(text)
            if result.get("error") or "result" not in result:raise ValueError("SSI MCP rejected operation")
            return result["result"]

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
        available={t["name"] for t in client.rpc("tools/list").get("tools",[])}
        results=[]
        for tool,arguments in TOOLS.items():
            if tool not in available:
                results.append({"tool":tool,"status":"unavailable"});continue
            response=client.rpc("tools/call",{"name":tool,"arguments":arguments(symbol)})
            if response.get("isError"):
                results.append({"tool":tool,"status":"source_error"});continue
            db.execute("INSERT OR REPLACE INTO ssi_context VALUES (?,?,?,?)",
                (symbol,tool,datetime.now(VN).isoformat(),json.dumps(response,ensure_ascii=False,allow_nan=False)))
            results.append({"tool":tool,"status":"fetched"})
        fetched=any(item["status"]=="fetched" for item in results)
        return {"status":"updated" if fetched else "source_error","results":results,"docs":DOCS,
                "message":"Đã lấy bằng chứng SSI; xem từng nguồn và kỳ trước khi kết luận." if fetched else "SSI MCP chưa trả dữ liệu đọc được cho mã này. Không suy diễn thành không có tin."}
    except HTTPError as error:
        return {"status":"requires_ssi_login" if error.code in (401,403) else "source_error",
                "message":"SSI MCP chưa cho phép truy cập hoặc token đã hết hạn.","docs":DOCS}
    except (OSError, ValueError, KeyError, TypeError):
        return {"status":"source_error","message":"Không đọc được SSI MCP. Không kết luận thiếu tin hoặc nguyên nhân khi truy vấn lỗi.","docs":DOCS}
