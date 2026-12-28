# R860 · Gegenproben für den gehaltenen Jog

Verglichen wurden `149de3a5` und `faf9065e`. Die Probe führt den jeweiligen Testkörper samt `sent`, `names`, `move`, `started`, `ended`, `stood` und `stoodFor` unter Node aus. Sie kontrolliert die Zeit der Mock-Antworten und die Folge der DOM-Benachrichtigungen unabhängig voneinander. Die Befehlsliste ist vorgegeben. Die Abfrage über `expect.poll` sieht in der Probe sofort den Endzustand. Das prüft die Entscheidungen des Testcodes. Browser, echte Netzlaufzeiten und Jog-Steuerung sind außerhalb der Probe.

## Ergebnis

Jede Zelle nennt Urteil, letzte Runde und Anzahl der Anmerkungen. Die normale Zufuhr hat 20 ms Abstand. Eine Lücke betrifft den ersten Aufruf der jeweiligen Runde. Bei den drei HUD-Fällen kommt die erste DOM-Benachrichtigung erst nach der angegebenen Dauer, während weitere Werte eintreffen.

| Verlauf | `149de3a5` | `faf9065e` |
|---|---|---|
| Normal, Ende beim Loslassen | PASS/1/0 | PASS/1/0 |
| Frühes Ende bei laufender Zufuhr und Anzeige | FAIL/1/0 | FAIL/1/0 |
| 920 ms Zufuhrlücke samt frühem Ende, dann normal | PASS/2/0 | PASS/2/1 |
| Zwei Lücken, dann normal | PASS/3/0 | PASS/3/2 |
| Drei Lücken, jedes Mal frühes Ende | FAIL/3/0 | FAIL/3/3 |
| Drei Lücken, Ende jeweils erst beim Loslassen | PASS/3/0 | **FAIL/3/3** |
| Lücke und zweiter Start, dann normal | PASS/2/0 | **FAIL/1/0** |
| Lücke und doppeltes Ende, dann normal | PASS/2/0 | **FAIL/1/0** |
| 250 ms bis zur Antwort | PASS/1/0 | PASS/1/0 |
| 251 ms bis zur Antwort, dann normal | PASS/1/0 | PASS/2/1 |
| HUD 449 ms | PASS/2/0 | PASS/1/0 |
| HUD 450 ms | PASS/2/0 | FAIL/1/0 |
| HUD 920 ms | PASS/2/0 | FAIL/1/0 |

Die dritte ungültige Runde wird ebenfalls vermerkt. Bei einer fehlerhaften Befehlsfolge scheitert bereits `ended()` vor der Anmerkung.

## Reproduktion

Den folgenden JavaScript-Block als `probe.cjs` in ein temporäres Verzeichnis legen. Vom Repository mit installierten WebUI-Abhängigkeiten aus mit dem Pfad in `D` ausführen.

```sh
git show 149de3a5:lcnc-webui/e2e/status-truth.spec.ts > "$D/149de3a5.ts"
git show faf9065e:lcnc-webui/e2e/status-truth.spec.ts > "$D/faf9065e.ts"
NODE_PATH="$PWD/lcnc-webui/node_modules" node "$D/probe.cjs"
```

```js
const assert = require("node:assert/strict");
const ts = require("typescript");
const show = rev => require("node:fs").readFileSync(__dirname+"/"+rev+".ts","utf8");
function testCode(rev) {
  const file = show(rev);
  const take = (a,b) => file.slice(file.indexOf(a), file.indexOf(b, file.indexOf(a)));
  const src = take("const NOISE =", "const strip =") +
    take("const move =", "/** Nothing changes") +
    take("const started =", 'test("silence under') +
    take("const stood =", "// Codex R808 MT-I291");
  return ts.transpile(src, {target:ts.ScriptTarget.ES2022});
}
async function run(code, rounds) {
  let body, n=0, time=0, since, cmds, mutation;
  const info={annotations:[]}, clock={now:()=>time};
  const test=(_,fn)=>{body=fn};
  test.setTimeout=()=>{};
  const expect=(v,msg)=>({toEqual:w=>assert.deepEqual(v,w,msg),
    toBeLessThan:w=>assert.ok(v<w,msg)});
  expect.poll=f=>({toBe:async w=>assert.equal(await f(),w),
                   toEqual:async w=>assert.deepEqual(await f(),w)});
  const page={locator:()=>({evaluate:f=>f({})}),evaluate:f=>f(),
    mouse:{up:()=>{if (!cmds.includes("jog_lease_end")) cmds.push("jog_lease_end")}}};
  class Observer {constructor(f){mutation=f} observe(){}}
  function ctl({op,data}) {
    if(op==="lastCmds") return {cmds:cmds.map(cmd=>({cmd}))};
    if(op!=="status_delta") throw Error(op);
    const {feed=20,hud=0,extra=[]}=rounds[n-1];
    const first=data.work_pos[0]===0;
    if(first)cmds.push(...extra);
    time+=first?feed:20;
    if(time-since>=hud) mutation();
  }
  const deps={test,expect,ctl,Date:clock,performance:clock,window:{},MutationObserver:Observer,
    open:()=>{n++;since=time;cmds=[]},press:()=>cmds.push("jog_cont")};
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
   hud920:[{hud:920},ok]
 };
 const old=testCode("149de3a5"), head=testCode("faf9065e");
 for (const [name,steps] of Object.entries(cases))
     console.log(name,await run(old,steps),await run(head,steps));
})().catch(e=>{console.error(e);process.exitCode=1});
```
