import json
import time
import urllib.request
import base64
from pathlib import Path
from websockets.sync.client import connect
p=Path('data')
tabs=json.load(urllib.request.urlopen('http://127.0.0.1:9226/json'))
ws=connect(next(x['webSocketDebuggerUrl'] for x in tabs if x['type']=='page'),max_size=20000000)
n=0
errors=[]
def call(method,**params):
 global n
 n+=1; req=n
 ws.send(json.dumps(dict(id=req,method=method,params=params)))
 while True:
  msg=json.loads(ws.recv())
  if msg.get('method')=='Runtime.exceptionThrown': errors.append(msg['params'])
  if msg.get('id')==req:
   if 'error' in msg: raise Exception(msg['error'])
   return msg.get('result',{})
def js(code):
 r=call('Runtime.evaluate',expression=code,returnByValue=True)
 if 'exceptionDetails' in r: raise Exception(r['exceptionDetails'])
 return r.get('result',{}).get('value')
def wait(code):
 for _ in range(180):
  if js(code): return
  time.sleep(.1)
 raise Exception('Timeout: '+code)
def capture(name):
 p.joinpath(name+'.png').write_bytes(base64.b64decode(call('Page.captureScreenshot',format='png')['data']))
try:
 call('Runtime.enable');call('Page.enable')
 call('Emulation.setDeviceMetricsOverride',width=1440,height=1080,deviceScaleFactor=1,mobile=False)
 call('Page.navigate',url='http://127.0.0.1:8765/')
 wait("document.querySelectorAll('.benchmark').length>0")
 js("document.querySelector('#overview-demo').click()")
 wait("chartData.source==='demo' && document.querySelectorAll('.cell').length>0")
 capture('dashboard-session')
 js("document.querySelector('#symbol-picker').value='HPG'; document.querySelector('#symbol-open').click()")
 wait("Boolean(!document.querySelector('#modal-symbol').hidden && document.querySelector('#symbol-chart-combined svg'))")
 capture('dashboard-symbol')
 print('symbol',js("({charts:document.querySelectorAll('#modal-symbol svg').length, title:document.querySelector('#modal-symbol-title').textContent})"))
 js("document.querySelector('[data-view=evaluation]').click()")
 wait("document.querySelectorAll('#study-results tr').length>0")
 capture('dashboard-evaluation')
 print('evaluation',js("document.querySelectorAll('#study-results tr').length"))
 js("document.querySelector('[data-view=session]').click(); document.querySelector('#btn-edit-watchlist').click()")
 print('watchlist',js("document.querySelector('#modal-watchlist').open"))
 js("document.querySelector('#btn-close-watchlist').click();document.querySelector('#btn-daily-report').click()")
 print('report',js("({open:document.querySelector('#modal-report').open, chars:document.querySelector('#report-content').textContent.length})"))
 js("document.querySelector('#modal-report').close(); document.querySelector('[data-view=overview]').click()")
 call('Emulation.setDeviceMetricsOverride',width=390,height=844,deviceScaleFactor=1,mobile=True)
 time.sleep(.4);capture('dashboard-mobile')
 print('mobile-overview',js("({width:innerWidth,content:document.documentElement.scrollWidth})"))
 js("document.querySelector('[data-view=session]').click()")
 time.sleep(.4);capture('dashboard-mobile-session')
 print('mobile-session',js("({width:innerWidth,content:document.documentElement.scrollWidth})"))
 print('errors',errors)
finally:
 call('Browser.close')
