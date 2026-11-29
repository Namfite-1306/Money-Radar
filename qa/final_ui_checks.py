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
 wait("typeof data !== 'undefined' && Boolean(data?.pipeline)")
 nav('session')
 assert js("!$('heat-empty').hidden && $('heat-legend').hidden && $('profile-panel').hidden && $('ranking-panel').hidden")
 capture('events-empty-desktop')
 js("$('empty-demo').click()")
 wait("data.source==='demo' && data.events.length>0 && slots.length>0")
 print('demo',js("({events:data.events.length,windows:data.rows.length})"))
 # Regression: no duplicated micro metrics, no lunch or missing-window aggregation.
 check=js("""(()=>{const r=(slot,delta)=>({board:'HOSE',symbol:'HPG',slot,segment:'a',buy:1,sell:0,net:1,value:10,price:100,price_return:0,whale_val:2,buy_active:delta,sell_active:0,delta});const out=aggregateRows([r('09:30',3),r('09:45',4),r('11:30',5),r('13:15',6)],2);return out.map(x=>({slot:x.slot,delta:x.delta,whale:x.whale_val}));})()""")
 assert check==[{'slot':'09:45','delta':7,'whale':4}],check
 print('aggregation',check)
 nav('events');wait("!$('event-dossier').hidden")
 assert js("document.querySelectorAll('#event-evidence>.evidence-section').length===4")
 capture('events-desktop')

 print('fpr',js("aggregateRows([{board:'HNX',symbol:'X',slot:'09:15',segment:'s',buy:8,sell:8,net:0,value:10,price:100,price_return:0},{board:'HNX',symbol:'X',slot:'09:30',segment:'s',buy:8,sell:8,net:0,value:10,price:100,price_return:0}],2)[0].fpr"))
 assert js("aggregateRows([{board:'HNX',symbol:'X',slot:'09:15',segment:'s',buy:8,sell:8,net:0,value:10,price:100,price_return:0},{board:'HNX',symbol:'X',slot:'09:30',segment:'s',buy:8,sell:8,net:0,value:10,price:100,price_return:0}],2)[0].fpr===1.6")
 nav('session');js("$('timeframe').value='30';renderAnalysis(true)")
 assert js("slots.length>0 && document.querySelectorAll('.cell').length>0")
 nav('events')
 call('Emulation.setDeviceMetricsOverride',width=390,height=844,deviceScaleFactor=1,mobile=True)
 time.sleep(.2);capture('events-mobile')
 js("$('event-title').scrollIntoView()")
 capture('events-mobile-evidence')
 assert js('document.documentElement.scrollWidth<=innerWidth')
 js("$('event-back').click()")
 nav('session');js("$('source').value='ssi';refresh()")
 wait("data.source==='ssi' && !$('heat-empty').hidden")
 capture('events-empty-mobile')
 assert js("$('heat-legend').hidden && $('profile-panel').hidden")
 assert js('document.documentElement.scrollWidth<=innerWidth')
 print('errors',errors)
 assert not errors
finally:
 call('Browser.close')
