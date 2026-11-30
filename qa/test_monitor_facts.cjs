"use strict";
const assert = require("node:assert/strict");
const {test} = require("node:test");
const {readFileSync} = require("node:fs");
const {resolve} = require("node:path");
const vm = require("node:vm");
const source = readFileSync(resolve(__dirname,"../web/monitor-ui.js"),"utf8");

function context() {
  const fields = Object.fromEntries(["monitor-save","monitor-feedback","monitor-symbols","monitor-net","monitor-ratio","monitor-enabled"].map(id=>[id,{value:"",disabled:false,textContent:""}]));
  fields["monitor-symbols"].value="HPG";fields["monitor-net"].value="1";fields["monitor-ratio"].value="20";
  const ctx = vm.createContext({Intl,Date,AbortController,setTimeout,clearTimeout,$:id=>fields[id],data:{source:"ssi",cloud:false,csrf_token:"fixture",monitor:{preferences:{min_coverage:.6}}}});
  vm.runInContext(source,ctx);
  vm.runInContext("renderMarketMonitor=()=>{}",ctx);
  return {ctx,fields};
}

test("no observations are distinct from zero qualifying signals",()=>{
  const {ctx}=context();
  const result=ctx.marketMonitorFacts({stocks:[],catalog:[{}],preferences:{symbols:[],min_net:1e9,min_ratio:.2,min_coverage:.6}});
  assert.equal(result.valid,0);assert.equal(result.buy,null);assert.equal(result.sell,null);
  assert.equal(ctx.marketMonitorFacts(null).valid,null);
});

test("counts require all thresholds and keep buy and sell separate",()=>{
  const {ctx}=context();
  const prefs={symbols:["HPG","HPG"],min_net:1e9,min_ratio:.2,min_coverage:.6};
  const row={pressure:2e9,pressure_ratio:.4,coverage:1,observed:"2026-11-27T09:20:00+07:00"};
  const stocks=[row,{...row,pressure:-2e9,pressure_ratio:-.4},{...row,coverage:.59},{...row,pressure_ratio:.1},{...row,pressure:1e8},{...row,pressure:NaN}];
  const result=ctx.marketMonitorFacts({stocks,catalog:stocks,preferences:prefs});
  assert.equal(result.buy,1);assert.equal(result.sell,1);assert.equal(result.watched,1);
  assert.equal(result.latest,row.observed);
});

test("newest observation is selected by actual time, not array order",()=>{
  const {ctx}=context();
  const result=ctx.marketMonitorFacts({stocks:[{observed:"bad"},{observed:"2026-11-27T09:30:00+07:00"},{observed:"2026-11-27T09:20:00+07:00"}],catalog:[],preferences:{}});
  assert.equal(result.latest,"2026-11-27T09:30:00+07:00");
  assert.equal(result.buy,null);
});

test("a delayed save cannot unlock or overwrite the demo feedback",async()=>{
  const {ctx,fields}=context();let release;
  ctx.fetch=()=>new Promise(resolve=>{release=resolve;});
  const pending=ctx.saveMonitor({preventDefault(){}});
  ctx.data.source="demo";fields["monitor-feedback"].textContent="Mô phỏng không sửa SSI";
  release({ok:true,json:async()=>({revision:1,symbols:["HPG"]})});
  await pending;
  assert.equal(fields["monitor-save"].disabled,true);
  assert.equal(fields["monitor-feedback"].textContent,"Mô phỏng không sửa SSI");
});

test("typing while a save is in flight preserves the newer draft",async()=>{
  const {ctx,fields}=context();let release;
  ctx.fetch=()=>new Promise(resolve=>{release=resolve;});
  const pending=ctx.saveMonitor({preventDefault(){}});
  fields["monitor-symbols"].value="HPG,FPT";
  vm.runInContext("monitorEditVersion++;monitorDirty=true",ctx);
  release({ok:true,json:async()=>({revision:2,symbols:["HPG"]})});
  await pending;
  assert.equal(fields["monitor-symbols"].value,"HPG,FPT");
  assert.equal(vm.runInContext("monitorDirty",ctx),true);
  assert.equal(vm.runInContext("monitorRevision",ctx),2);
  assert.match(fields["monitor-feedback"].textContent,/vẫn chưa lưu/);
});

test("confidence intervals are not displayed for insufficient or invalid data",()=>{
  const ctx=vm.createContext({Intl,Date});
  vm.runInContext(readFileSync(resolve(__dirname,"../web/market-study.js"),"utf8"),ctx);
  assert.match(ctx.marketConfidenceText({horizons:{"15m":{raw:{days:1,ci:[.01,.02]}}}}),/Chưa đủ/);
  assert.match(ctx.marketConfidenceText({horizons:{"15m":{raw:{days:5,ci:[.02,.01]}}}}),/Chưa đủ/);
  const valid=ctx.marketConfidenceText({horizons:{"15m":{raw:{days:5,ci:[.01,.02]}}}});
  assert.match(valid,/95%/);assert.match(valid,/5 phiên/);
});
