"""Local CDP QA for offline readiness and market evaluation (isolated browser on 9237)."""
import base64
import json
from pathlib import Path
from time import monotonic, sleep
from urllib.request import urlopen

from websockets.sync.client import connect

out = Path("data")
with urlopen("http://127.0.0.1:9237/json") as response: tabs = json.load(response)
socket = connect(next(t["webSocketDebuggerUrl"] for t in tabs if t["type"] == "page"), max_size=30_000_000)
sequence = 0; errors = []; checks = {}


def call(method, **params):
    global sequence
    sequence += 1; identity = sequence
    socket.send(json.dumps({"id":identity,"method":method,"params":params}))
    while True:
        message = json.loads(socket.recv())
        if message.get("method") == "Runtime.exceptionThrown": errors.append(message["params"])
        if message.get("id") == identity:
            if "error" in message: raise RuntimeError(message["error"])
            return message.get("result", {})


def js(expression, await_promise=False):
    result = call("Runtime.evaluate",expression=expression,returnByValue=True,awaitPromise=await_promise)
    if result.get("exceptionDetails"): raise RuntimeError(result["exceptionDetails"])
    return result.get("result",{}).get("value")


def wait(expression, seconds=45):
    end = monotonic()+seconds
    while monotonic() < end:
        if js(expression): return
        sleep(.1)
    raise RuntimeError("Timeout: "+expression)


def capture(name):
    (out/name).write_bytes(base64.b64decode(call("Page.captureScreenshot",format="png")["data"]))


try:
    call("Runtime.enable"); call("Page.enable")
    call("Emulation.setDeviceMetricsOverride",width=1440,height=1100,deviceScaleFactor=1,mobile=False)
    call("Page.navigate",url="http://127.0.0.1:8771/")
    wait("typeof data!=='undefined' && data?.source==='ssi' && document.querySelector('#readiness-checks').children.length>0")
    checks["weekend_status"] = "Ngoài giờ" in js("document.querySelector('#readiness-summary').textContent")
    checks["summary_does_not_invent_zero_signals"] = js("document.querySelector('#monitor-buy-count').textContent==='—' && document.querySelector('#monitor-sell-count').textContent==='—'")
    checks["method_explains_coverage"] = js("document.querySelector('#monitor-brief-heading').closest('section').textContent.includes('Độ phủ phân loại')")
    js("setView('evaluation')")
    wait("document.querySelector('#market-study-results').children.length===3")
    checks["ssi_empty_not_fake_zero_return"] = js("document.querySelector('#market-study-results').textContent.includes('Chưa có cảnh báo')")
    capture("offline-market-ssi.png")
    js("document.querySelector('#source').value='demo';pinnedDay=null;refresh()")
    wait("data?.source==='demo' && document.querySelector('#market-study-note').textContent.includes('MÔ PHỎNG')")
    checks["demo_labeled"] = js("document.querySelector('#market-study-note').textContent.includes('cùng bộ dữ liệu')")
    checks["demo_cannot_save_real_preferences"] = js("document.querySelector('#monitor-save').disabled && document.querySelector('#monitor-enabled').disabled")
    checks["all_horizons"] = js("document.querySelector('#market-study-results').children.length===3")
    js("document.querySelector('#market-study-episodes button').click()")
    wait("document.querySelector('#market-dossier-content').textContent.includes('Ngưỡng đã đóng băng')")
    checks["dossier_evidence"] = js("!document.querySelector('#market-dossier').hidden && document.querySelector('#market-dossier-content').textContent.includes('MÔ PHỎNG')")
    checks["news_removed"] = js("!document.querySelector('#report-explain') && !document.querySelector('#stock-report-heading').textContent.includes('nguyên nhân')")
    capture("offline-market-demo-desktop.png")
    js("document.querySelector('#scope').value='HNX';document.querySelector('#scope').dispatchEvent(new Event('change'))")
    wait("document.querySelector('#market-study-note').textContent.includes('HNX') && !document.querySelector('#market-study-refresh').disabled")
    checks["board_filter"] = True
    js("window.qaFetch=window.fetch;window.fetch=(url,options)=>String(url).startsWith('/api/market-evaluation')?Promise.reject(new Error('fixture offline')):qaFetch(url,options);document.querySelector('#market-study-refresh').click()")
    wait("document.querySelector('#market-study-note').textContent.includes('Chưa tải được')")
    checks["failure_clears_previous_results"] = js("document.querySelector('#market-study-results').children.length===0 && !document.querySelector('#market-study-refresh').disabled")
    js("window.fetch=qaFetch;document.querySelector('#market-study-refresh').click()")
    wait("document.querySelector('#market-study-results').children.length===3 && !document.querySelector('#market-study-refresh').disabled")
    checks["retry_recovers"] = True
    # Hold two valid responses and release them in reverse order.
    js("window.qaPending=[];window.fetch=(url,options)=>String(url).startsWith('/api/market-evaluation')?new Promise((resolve,reject)=>qaPending.push({url,options,resolve,reject})):qaFetch(url,options);document.querySelector('#market-study-unit').value='window';document.querySelector('#market-study-unit').dispatchEvent(new Event('change'));document.querySelector('#market-study-unit').value='episode';document.querySelector('#market-study-unit').dispatchEvent(new Event('change'))")
    wait("qaPending.length===2")
    js("qaFetch(qaPending[1].url).then(response=>qaPending[1].resolve(response))",True)
    wait("document.querySelector('#market-study-note').textContent.includes('cửa sổ đầu mỗi đợt') && !document.querySelector('#market-study-refresh').disabled")
    js("qaFetch(qaPending[0].url).then(response=>qaPending[0].resolve(response))",True)
    sleep(.15)
    checks["late_response_rejected"] = js("document.querySelector('#market-study-note').textContent.includes('cửa sổ đầu mỗi đợt')")
    js("window.fetch=qaFetch")
    call("Emulation.setDeviceMetricsOverride",width=390,height=844,deviceScaleFactor=1,mobile=True)
    js("document.querySelector('#market-study-heading').scrollIntoView()")
    checks["mobile_no_page_overflow"] = js("document.documentElement.scrollWidth<=innerWidth")
    capture("offline-market-demo-mobile.png")
    js("setView('monitor');loadReadiness(true)")
    wait("document.querySelector('#readiness-summary').textContent.includes('Đang mô phỏng')")
    capture("offline-readiness-mobile.png")
    js("document.querySelector('#monitor-brief-heading').scrollIntoView()")
    checks["facts_mobile_no_page_overflow"] = js("document.documentElement.scrollWidth<=innerWidth")
    capture("offline-monitor-facts-mobile.png")
    checks["runtime_errors"] = len(errors) == 0
    report = {"checks":checks,"errors":errors,"passed":all(checks.values()),
              "limits":"Edge headless: desktop 1440x1100 và viewport mobile 390x844; chưa kiểm tra trên thiết bị cảm ứng vật lý."}
    (out/"offline-ui-report.json").write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding="utf-8")
    print(json.dumps(report,ensure_ascii=True,indent=2))
    if not report["passed"]: raise SystemExit(1)
finally:
    socket.close()
