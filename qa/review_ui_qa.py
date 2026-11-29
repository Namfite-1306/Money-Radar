import json
import time
import urllib.request
import base64
from pathlib import Path
from websockets.sync.client import connect
p=Path('data')
tabs=json.load(urllib.request.urlopen('http://127.0.0.1:9226/json'))
ws=connect(next(x['webSocketDebuggerUrl'] for x in tabs if x['type']=='page'),max_size=30000000)
n=0;errors=[]
def call(method,**params):
 global n
 n+=1; req=n; ws.send(json.dumps(dict(id=req,method=method,params=params)))
 while True:
  msg=json.loads(ws.recv())
  if msg.get('method')=='Runtime.exceptionThrown': errors.append(msg['params'])
  if msg.get('id')==req:
   if 'error' in msg: raise Exception(msg['error'])
   return msg.get('result',{})
def js(code,awaitPromise=False):
 r=call('Runtime.evaluate',expression=code,returnByValue=True,awaitPromise=awaitPromise)
 if 'exceptionDetails' in r: raise Exception(r['exceptionDetails'])
 return r.get('result',{}).get('value')
def wait(code):
 for _ in range(450):
  if js(code):return
  time.sleep(.1)
 raise Exception('Timeout: '+code)
def capture(name):
 p.joinpath(name+'.png').write_bytes(base64.b64decode(call('Page.captureScreenshot',format='png')['data']))
def nav(name):js("document.querySelector('[data-view="+name+"]').click()")


try:
 call('Runtime.enable');call('Page.enable')
 call('Emulation.setDeviceMetricsOverride',width=1440,height=1100,deviceScaleFactor=1,mobile=False)
 call('Page.navigate',url='http://127.0.0.1:8771/')
 wait("typeof data!=='undefined' && Boolean(data?.monitor)")
 js("window.qaNativeFetch=window.fetch;window.qaPending=[];window.fetch=(url,options)=>String(url).startsWith('/api/stock-report')||String(url).startsWith('/api/ssi-context')?new Promise((resolve,reject)=>qaPending.push({url:String(url),resolve,reject})):qaNativeFetch(url,options)")
 js("$('report-symbol').value='HPG';loadStockReport()")
 wait('qaPending.length===1')
 js('renderMarketMonitor()')
 assert js("$('report-load').disabled"),'polling reenabled a busy report'
 js("$('report-symbol').value='FPT';$('report-symbol').dispatchEvent(new Event('input'));loadStockReport()")
 wait('qaPending.length===2')
 js("qaPending[1].resolve({ok:true,json:async()=>({current:null,indicator_changes:[],assessment:'NEW_REPORT_FPT',fundamentals:{observations:[],changes:[]},explanation:{conclusion:'No cause inferred',candidates:[],note:''},context:[],news:[]})})")
 wait("$('stock-report-content').textContent.includes('NEW_REPORT_FPT')")
 js("qaPending[0].reject(new Error('old failed request'))")
 wait('!reportBusy')
 assert js("$('stock-report-content').textContent.includes('NEW_REPORT_FPT')")
 print('late_error_does_not_replace_new_report',True)
 js("$('report-enrich').click()")
 wait('qaPending.length===3')
 js("$('report-symbol').value='HPG';$('report-symbol').dispatchEvent(new Event('input'));qaPending[2].resolve({ok:true,json:async()=>({status:'requires_ssi_login',message:'OLD_AUTH_RESULT'})})")
 assert js("!$('stock-report-content').textContent.includes('OLD_AUTH_RESULT')")
 js("window.fetch=qaNativeFetch;$('stock-report-form').requestSubmit()")
 wait("$('stock-report-content').textContent.includes('Nhận định đầu tư cơ bản')")
 js("$('source').value='demo';refresh()")
 wait("data.source==='demo' && data.monitor.stocks.length>0")
 print("source_diagnostic",js("({notice:$('notice').textContent,key:monitorReportKey,source:data.source})"))
 print("render_diagnostic",js("(()=>{try{renderAnalysis();return 'ok'}catch(e){return e.stack}})()"))
 assert js("$('stock-report-content').textContent.includes('Bộ lọc đã thay đổi')")
 js("$('stock-report-form').requestSubmit()")
 wait("$('stock-report-content').textContent.includes('không tạo thành nhận định đầu tư')")
 js("$('stock-report-heading').scrollIntoView()")
 capture('review-report-desktop')
 call('Emulation.setDeviceMetricsOverride',width=390,height=844,deviceScaleFactor=1,mobile=True)
 nav('monitor');time.sleep(.2)
 assert js('document.documentElement.scrollWidth<=innerWidth')
 capture('review-monitor-mobile')
 print('source_change_invalidates_report',True)
 print('errors',errors)
 assert not errors
finally:
 call('Browser.close')
