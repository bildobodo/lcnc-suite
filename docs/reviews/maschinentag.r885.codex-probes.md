# R885 · Gehaltener Jog bei einer Lücke im Seitentakt

Vergleich von `43d38123` und `718e22f7` mit Node 22.24.0. Der einzige Commit ändert `lcnc-webui/e2e/status-truth.spec.ts`. Die Probe erweitert die [13 Fälle von R860](maschinentag.r860.codex-probes.md) um 16 Fälle. Sie führt den jeweiligen Testkörper samt Messung und Befehlsprüfungen aus. Eine simulierte Uhr steuert die Antworten des Mocks, die DOM-Benachrichtigungen für X und die Timer-Aufrufe. Die Liste der Befehle ist vorgegeben. `expect.poll` sieht sofort den jeweiligen Stand. Die Probe prüft die Testentscheidungen. Sie misst keine echte Browserlast.

## Ergebnis

Je Zeile folgen auf den Fall die Ergebnisse für `43d38123` und `718e22f7`. Die drei Angaben stehen für Urteil, letzte Runde und Anzahl der Anmerkungen zu verworfenen Runden. FAIL ist bei den Negativkontrollen beabsichtigt.

```text
clean PASS/1/0 PASS/1/0
early FAIL/1/0 FAIL/1/0
retry PASS/2/1 PASS/2/1
retry2 PASS/3/2 PASS/3/2
stopped3 FAIL/3/3 FAIL/3/3
noValidRound FAIL/3/3 FAIL/3/3
secondStart FAIL/1/0 FAIL/1/0
extraEnd FAIL/1/0 FAIL/1/0
feed250 PASS/1/0 PASS/1/0
feed251 PASS/2/1 PASS/2/1
hud449 PASS/1/0 PASS/1/0
hud450 FAIL/1/0 FAIL/1/0
hud920 FAIL/1/0 FAIL/1/0
tick250 FAIL/1/0 FAIL/1/0
tick251 FAIL/1/0 PASS/2/1
tick600 FAIL/1/0 PASS/2/1
tick3 FAIL/1/0 FAIL/3/3
mixed FAIL/2/1 PASS/3/2
allBad FAIL/1/0 FAIL/3/3
secondAfterPause FAIL/1/0 FAIL/1/0
endsTwice FAIL/1/0 FAIL/1/0
missingEnd FAIL/1/0 FAIL/1/0
missingStart FAIL/1/0 FAIL/1/0
hud572 FAIL/1/0 FAIL/1/0
xTail FAIL/1/0 FAIL/1/0
tickOnly3 PASS/1/0 FAIL/3/3
earlyThenPause FAIL/1/0 PASS/2/1
tail FAIL/1/0 PASS/2/1
separate FAIL/1/0 PASS/2/1
```

- Die ersten 13 Folgen behalten ihr Urteil. Bei `tick250` und `tick251` bleibt X jeweils 480 ms unverändert. Erst bei 251 ms Taktlücke kommt eine zweite Runde. `hud572` scheitert bei laufendem Takt weiterhin sofort.
- `tick600` enthält ein frühes Ende, `tick3` jeweils ein Ende beim Loslassen. Drei Runden ohne ausreichend gleichmäßigen Takt scheitern auch mit kurzen X-Lücken (`tickOnly3`). `tail` erfasst die letzten 600 ms ohne weiteren Aufruf beider Beobachter. Bei `xTail` fehlt nur die X-Meldung in den letzten 500 ms.
- `separate` hält zuerst X für 480 ms an. Von 4000 bis 4300 ms pausieren beide Beobachter. Bei `earlyThenPause` steht das Ende bereits beim ersten Wert in der Liste, die Pause kommt erst bei 4000 ms. Beide Folgen bestehen mit einer sauberen zweiten Runde. Die drei Maxima erlauben keine zeitliche Zuordnung. Das ist die Grenze der Regel für ganze Runden.

## Wiederholung

Im Repository den folgenden Block ausführen. Er liest den JavaScript-Code aus dieser Datei.

```sh
D=$(mktemp -d)
git show 43d38123:lcnc-webui/e2e/status-truth.spec.ts > "$D/43d38123.ts"
git show 718e22f7:lcnc-webui/e2e/status-truth.spec.ts > "$D/718e22f7.ts"
sed -n '/^```js$/,/^```$/p' docs/reviews/maschinentag.r885.codex-probes.md | sed '1d;$d' > "$D/probe.cjs"
node --no-warnings "$D/probe.cjs"
```

```js
const assert = require("node:assert/strict");
const strip = require("node:module").stripTypeScriptTypes;
const show = rev => require("node:fs").readFileSync(__dirname+"/"+rev+".ts","utf8");
function testCode(rev) {
  const file = show(rev);
  const take = (a,b) => file.slice(file.indexOf(a), file.indexOf(b, file.indexOf(a)));
  const src = take("const NOISE =", "const strip =") +
    take("const move =", "/** Nothing changes") +
    take("const started =", 'test("silence under') +
    take("const stood =", "// Codex R808 MT-I291");
  return strip(src);
}
async function run(code, rounds) {
  let body, n=0, time=0, since, cmds, mutation, tick;
  const info={annotations:[]}, clock={now:()=>time};
  const test=(_,fn)=>{body=fn};
  test.setTimeout=()=>{};
  const expect=(v,msg)=>({toEqual:w=>assert.deepEqual(v,w,msg),
    toBeLessThan:w=>assert.ok(v<w,msg)});
  expect.poll=f=>({toBe:async w=>assert.equal(await f(),w),
                   toEqual:async w=>assert.deepEqual(await f(),w)});
  const page={locator:()=>({evaluate:f=>f({})}),evaluate:f=>f(),
    mouse:{up:()=>{if (!rounds[n-1].lost && !cmds.includes("jog_lease_end")) cmds.push("jog_lease_end")}}};
  class Observer {constructor(f){mutation=f} observe(){}}
  function ctl({op,data}) {
    if(op==="lastCmds") return {cmds:cmds.map(cmd=>({cmd}))};
    if(op!=="status_delta") throw Error(op);
    const {feed=20,hud=0,pause=0,at=0,xTail=Infinity,tail=Infinity,extra=[]}=rounds[n-1];
    const first=data.work_pos[0]===0;
    if(first)cmds.push(...extra);
    const end=time+(first?feed:20);
    while(time<end) {
      const t=++time-since;
      if(t>tail || (t>at && t<at+pause))continue;
      const beat=t===at+pause || (t-(t<at?0:pause))%20===0;
      if(beat && tick)tick();
      if(t<=xTail && t>=hud && (t===hud || beat))mutation();
    }
  }
  const deps={test,expect,ctl,Date:clock,performance:clock,window:{},MutationObserver:Observer,
    setInterval:(cb,ms)=>{assert.equal(ms,20);tick=cb},
    open:()=>{n++;since=time;cmds=[];tick=null},
    press:()=>{if(!rounds[n-1].noStart)cmds.push("jog_cont")}};
  Function(...Object.keys(deps),code)(...Object.values(deps));
  let result="PASS";
  try {await body({page},info)}
  catch(e){if(e.code!=="ERR_ASSERTION")throw e;result="FAIL"}
  return [result,n,info.annotations.length].join("/");
}
(async()=>{
 const ok={}, gap={feed:920}, early={extra:["jog_lease_end"]}, both={...gap,...early};
 const cases={
   clean:[ok], early:[early], retry:[both,ok], retry2:[gap,both,ok],
   stopped3:[both,both,both], noValidRound:[gap,gap,gap],
   secondStart:[{...gap,extra:["jog_lease_end","jog_cont"]},ok],
   extraEnd:[{...gap,extra:["jog_lease_end","jog_lease_end"]},ok],
   feed250:[{feed:250}], feed251:[{feed:251},ok],
   hud449:[{feed:49,hud:449},ok], hud450:[{feed:50,hud:450},ok],
   hud920:[{hud:920},ok],
   tick250:[{pause:250,hud:480},ok], tick251:[{pause:251,hud:480},ok],
   tick600:[{pause:600,...early},ok], tick3:Array(3).fill({pause:600}),
   mixed:[gap,{pause:600},ok], allBad:[{pause:600},gap,{pause:300}],
   secondAfterPause:[{pause:600,extra:["jog_cont"]},ok],
   endsTwice:[{pause:600,extra:["jog_lease_end","jog_lease_end"]},ok],
   missingEnd:[{pause:600,lost:true},ok], missingStart:[{noStart:true},ok],
   hud572:[{hud:572},ok], xTail:[{xTail:5500},ok],
   tickOnly3:Array(3).fill({pause:300}), earlyThenPause:[{...early,at:4000,pause:300},ok],
   tail:[{tail:5400},ok], separate:[{hud:480,at:4000,pause:300},ok]
 };
 const old=testCode("43d38123"), head=testCode("718e22f7");
 for (const [name,steps] of Object.entries(cases))
     console.log(name,await run(old,steps),await run(head,steps));
})().catch(e=>{console.error(e);process.exitCode=1});
```
