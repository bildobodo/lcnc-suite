# R906 · Gegenproben zu MT-I430 · 30. Dezember 2026

Stand `2c55c093`. Aus dem Baum mit den Review-Dateien in Bash starten. Der Testkopf aus R905 liefert die Importe. Die Sitzungsfunktionen, der Publisher und der Kontaktspeicher stammen vom geprüften Kopf. Die Hilfsfunktionen aus dem [R905-Beleg](maschinentag.r905.codex-probes.md) laufen ohne dessen simulierte Korrektur.

```bash
root=$PWD
scratch=$(mktemp -d)
git archive 2c55c093 lcnc-webui | tar -x -C "$scratch"
ln -s "$root/lcnc-webui/node_modules" "$scratch/lcnc-webui/node_modules"
git show c5119392:lcnc-webui/src/viewer/checkWiring.test.ts |
  sed '/^function owner()/,$d' > "$scratch/lcnc-webui/src/viewer/r905Probe.test.ts"
sed -n '/^cat >>r905Probe.test.ts/,/^EOF$/p' docs/reviews/maschinentag.r905.codex-probes.md |
  sed '1d;$d' >> "$scratch/lcnc-webui/src/viewer/r905Probe.test.ts"
cd "$scratch/lcnc-webui"
node_modules/.bin/vitest run --no-cache --maxWorkers=1 --configLoader runner src/viewer/{r905Probe,checkWiring,contactPublisher,collisionWorkerOwner,collisionWorkerTransport,fatPaths}.test.ts
cd src/viewer
sed -e '/^for (const failure/,$d' -e 's/now:()=>clock++/now:()=>clock+=10/' -e 's/"running"\])/"running","phase:()=>_contacts.phase","step:()=>tasks.shift()()","ids:()=>_contacts.ids()","newRun:()=>{_colReqId++;collisionBusy.value=true;worker()}"])/' r905Probe.test.ts >r906Delta.test.ts
cat >>r906Delta.test.ts <<'EOF'
for (const phase of [1,2,4]) for(const failure of [true,false]) it("phase "+phase+" failure "+failure,async()=>{
  const ui=probe(), stop=ui.start(), w=ui.worker()
  const st=new ContactStore(12,0)
  for(let e=0;e<4097;e++){
    const ep=st.episodes.append({pair:0,ordinal:e,flags:0,onset:e,end:e+.5,closeAt:e,closeDist:0,firstIv:NONE,ivCount:1})
    st.episodes.set(ep,"firstIv",st.intervals.append({episode:ep,enter:e,exit:e+.5,flags:0,next:NONE,witness:e,freeAt:NaN}))
  }
  ui.post({progress:0.25,partial:result({truncated:{covered:0.25,reason:"running"}}),
    contacts:[st.takeDelta(true)!], contactPairs:[["tool","part"]]})
  for(let i=0;i<30 && ui.phase()!==phase;i++)ui.step()
  expect(ui.phase()).toBe(phase)
  expect(ui.ids()).toEqual([12])
  if(failure)w.onerror({message:"intentional"})
  await ui.flush()
  expect(ui.running()).toBe(false)
  expect(ui.ids()).toEqual(failure ? [] : [12])
  expect(ui.state()).toMatchObject({worker:!failure,busy:!failure,progress:failure?0:0.25,partial:!failure,resumable:false})
  if(failure) {
     ui.newRun()
     w.onmessage({data:{id:12,stopped:true,result:result()}})
     ui.post({id:14,progress:0.7,partial:result()})
     await ui.flush()
     expect(ui.state()).toMatchObject({worker:true,busy:true,progress:0.7,partial:true,resumable:false})
     expect(ui.ids()).toEqual([14])
  }
  stop()
})
EOF
cd ../..; node_modules/.bin/vitest run --no-cache --maxWorkers=1 --configLoader runner src/viewer/r906Delta.test.ts
```

113/113 und 6/6 grün. Die Zusatzprobe unterbricht den echten Publisher in den Phasen 1, 2 und 4. Die Ansicht hat keine Tracks. Bei Ausfall muss der Eintrag 12 verschwinden, der nächste Lauf nimmt seine eigenen Daten an. Ohne Ausfall bleiben Eintrag und Zwischenstand erhalten.

## Jede Änderung einzeln zurücknehmen

Im selben Auszug ab `lcnc-webui`. Die Zeilen beziehen sich auf den geprüften Kopf. Die Änderungen betreffen nur Kopien.

```bash
cd src/viewer
sed '728d' collisionSession.ts > r906M-norelease.fixture.ts
sed '726d' collisionSession.ts > r906M-noid.fixture.ts
for mode in norelease noid; do
  sed "s/collisionSession\.ts/r906M-$mode.fixture.ts/g" r906Delta.test.ts > "r906Delta-$mode.test.ts"
  sed "s/collisionSession\.ts/r906M-$mode.fixture.ts/g" checkWiring.test.ts > "r906W-$mode.test.ts"
done
cd ../..
node_modules/.bin/vitest run --no-cache --maxWorkers=1 --configLoader runner src/viewer/r906Delta-*.test.ts
node_modules/.bin/vitest run --no-cache --maxWorkers=1 --configLoader runner src/viewer/r906W-*.test.ts -t 'the coordinator owner after a native failure'
```

Die Zusatzprobe wird je Änderung in den drei Ausfallfällen rot. Alle Kontrollen bleiben grün. Die fünf Fälle in `checkWiring` melden zweimal Rot ohne neue Nummer und bleiben ohne Freigabe alle grün. Ergänzt man in `waiting()` den Zugriff `ids = () => _contacts.ids()` und nach `await ui.flush()` die Prüfung `if (failure) expect(ui.ids()).toEqual([])`, fällt auch die fehlende Freigabe im Parkfall auf. Am unveränderten Produkt besteht die zusätzliche Prüfung.

## Speicherprüfung

In einer Kopie von `toolpathController.ts` unmittelbar nach `const pre = u32(nV + 1);` in `prepareOverlays` den Puffer mit `(s as any).__r906Leaked = pre;` festhalten. Die kopierte `fatPaths.test.ts` auf diese Kopie zeigen lassen. Für die Beobachtung vor `await survivors(refs, held)` eine WeakRef auf `c` anlegen und danach auslesen. Mit dem Filter `-t 'everything a build.*table'` scheitern beide Varianten wie erwartet. Der Controller lebt noch, 532 und 24 Byte sind jeweils außerhalb der erfassten Puffer sichtbar.
