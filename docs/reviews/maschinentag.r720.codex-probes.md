# R720 · Gegenproben vom 19. Dezember 2026

## MT-I176 und gemeinsamer Kopf

In `/home/cnc/lcnc-suite-abort` (`d7116ef5`) und
`/home/cnc/lcnc-suite-hold` (`2988e077`) je 206 bestanden.

```bash
/home/cnc/lcnc-suite/lcnc-gateway/.venv/bin/python3 -I -B -m pytest \
  -p no:cacheprovider -o addopts= -q --tb=short \
  scripts/test_select/test_{http_paths,replay,firefox}.py \
  scripts/test_select/test_selector.py::test_every_read_site_is_declared_exactly
```

`git diff --check 72aa56be..2988e077` ist sauber. Die beiden
Haltebalken-Patches liefern dieselbe Prüfsumme
`ff93bfb427771ad0b65d5fd46518f02423ac8b07d1dfc22d4aa7cb91ada1f521`.

```bash
git diff 72aa56be c1305174 | sha256sum
git diff d7116ef5 2988e077 | sha256sum
```

## MT-I177 · Grenzen bei später Abfrage

Aus `/home/cnc/lcnc-suite-hold/lcnc-webui`. Die Probe übernimmt
die Messung, die Polls und den Vergleich aus dem Test selbst.
Dokument, Uhr, CDP und Observer sind simuliert. Die Zustellung ist bei
431 ms. Beide Polls kommen erst bei 1400 ms zum Zug, wenn der Block
bereits sichtbar ist. Nur der Vergleich der Zeitpunkte im Dokument
kann die Fälle dann noch unterscheiden.

```bash
node <<'JS'
const fs = require("node:fs"), ts = require("typescript"), vm = require("node:vm");
const {expect}=require("@playwright/test");
const spec=fs.readFileSync("e2e/safety-during-edit.spec.ts","utf8");
const start=spec.indexOf("    expect(await jogShown(page)",spec.indexOf('test("a cancelled touch ends its press at once'));
const end=spec.indexOf("\n  });",start);
if(start<0||end<0)throw Error("test body missing");
const js=ts.transpileModule("(async()=>{"+spec.slice(start,end)+"\n})()",{compilerOptions:{target:ts.ScriptTarget.ES2022}}).outputText;
async function trial(delay){
  let delivered,changed,now=0,shown=false;
  const window={};
  const document={
    addEventListener(type,f){if(type==="pointercancel")delivered=f;},
    querySelector(){return {offsetParent:shown?{}:null};}
  };
  const page={evaluate:f=>f(),waitForTimeout:()=>{}};
  const cdp={send(key,opt){
    if(opt.type!=="touchCancel")return;
    now=431; delivered();
    now+=delay; shown=true; changed();
    now=1400; // both polls see complete data, even for the slow case
  }};
  try{
    await vm.runInNewContext(js,{expect,page,cdp,window,document,performance:{now:()=>now},
      MutationObserver:class{observe(){} constructor(f){changed=f;}},
      jogShown:()=>shown,p1:{},sent:async()=>[]});
    return "pass";
  }catch(e){
    if(!e.message.includes("ms from the cancel's delivery")) throw e;
    return "fail";
  }
}
(async()=>{for(const ms of [0,399,400,500,505]) console.log(ms,await trial(ms));})();
JS
```

```text
0 pass
399 pass
400 fail
500 fail
505 fail
```

Dazu die vorhandenen Browserprotokolle in `~/claude-work/joint/`.
`specs.log` enthält 76 bestandene Fälle. `specs.sh` ersetzt im Mutanten
die unmittelbare Freigabe durch `endPointerAfter` mit
`PRESS_NO_CLICK_MS`. `mutant.log` meldet 501 ms am Vergleich in
`safety-during-edit.spec.ts:337`. Die gesicherte
`inputSession.ts.orig` stimmt mit dem Quelltext am Kopf überein.

## MT720-01 · Relative Bewegung von einem Zwischenwert

Die zugesandte Fassung von `plan-speeds-v3.md` ist bytegleich mit
`plan-speeds-v3.sent.md`. Die Probe nutzt die eingebetteten
JavaScript-Funktionen `row` und `setV` aus dem lokalen Mockup.
Nach dem Anlegen der Zeile wird ein externer Ausgangswert als
`v0` gesetzt. Ein `pointermove` mit horizontalem Delta 0 steht
auch für eine rein senkrechte Bewegung. Der Marker `change` zeigt,
wann die Bedingung aus Planzeile 80 zuträfe. Der Plan ist noch
nicht gebaut. Hier geht kein Befehl an ein Gerät.

```bash
node <<'JS'
const fs=require("node:fs"), vm=require("node:vm");
const text=fs.readFileSync(process.env.HOME+"/claude-work/sliders/mockup_c.py","utf8");
const mock=text.split('JS = """')[1].split('"""')[0];
const events={};
const element={style:{},classList:{toggle(){}},setPointerCapture(){}};
const document={addEventListener(){},getElementById(id){
  return {...element,addEventListener(k,f){events[id+"."+k]=f;}};
}};
const env=vm.createContext({document});
vm.runInContext(mock+'\nrow("r",25,100,100,25,"%",100,0,200); this.r=S.r;',env);
for(const v0 of [100,90,65,10]){
  for(const dx of [-1,0,1]){
    env.r.v=v0;
    events["r-hit.pointerdown"]({clientX:150,pointerId:1});
    events["r-hit.pointermove"]({clientX:150+dx,pointerId:1});
    events["r-hit.pointerup"]({pointerId:1});
    console.log(v0, dx, env.r.v, env.r.v!==v0?"change":"-");
  }
}
JS
```

```text
100 -1 100 -
100 0 100 -
100 1 100 -
90 -1 100 change
90 0 100 change
90 1 100 change
65 -1 75 change
65 0 75 change
65 1 75 change
10 -1 25 change
10 0 25 change
10 1 25 change
```

Bei 200 px Weg entsprechen −1 px genau −0,375 Prozentpunkten.
Die Rundung auf das absolute 25er-Raster macht aus 89,625 den
Wert 100. Schon das Klemmen auf den unteren Anschlag erhöht einen
Ausgangswert von 10 auf 25. Beim relativen Ziehen muss auch der
unveränderte externe Wert ein zulässiges Ergebnis der Geste sein.
