# R652 · Prüfung der Präzisierungen in v3.2

[Ergebnisse](maschinentag.r652.codex-evidence.json) zu `90f56290`. Das Modell nutzt die [R651-Sonde](maschinentag.r651.codex-probes.md) auf `bb6259ae`. Kein Produktlauf.

```sh
probe_dir=$(mktemp -d)
git archive bb6259ae -- lcnc-gateway | tar -x -C "$probe_dir"
sed -n '/^```python$/,/^```$/p' docs/reviews/maschinentag.r651.codex-probes.md | sed '1d;$d' > "$probe_dir/r651.py"
sed -n '/^```python$/,/^```$/p' docs/reviews/maschinentag.r652.codex-probes.md | sed '1d;$d' > "$probe_dir/r652.py"
(cd "$probe_dir" && python3 -B r652.py) | diff -u docs/reviews/maschinentag.r652.codex-evidence.json -
```

`mark` ersetzt die Auswahl durch die Marke aus Punkt 4. Der Tabellenhinweis kann wie in der Basis die jüngste Version verbuchen. Die Marke wird erst im erfolgreichen Sendezweig mit der gewählten Version fortgeschrieben. `in_read` gibt beim Lesen noch Stand 1 zurück, während die Version auf 2 steigt. Alle drei Stände haben sichtbare Metadaten.

`edge` rechnet die Punkte 2 und 9 mit einem einzelnen Wechsel eines beständigen Umschlagfelds durch. Die letzte globale Aktivität liegt bei 0 ms. Bis 2000 ms wird durchgehend gesendet. Die Liste nennt nur Sendungen **ab** 2000 ms. Der erste ruhige Takt sendet und legt die Basis an. Der nächste Abschnitt prüft die physikalische Grenze mit Dezimalzahlen.

```python
from pathlib import Path
from decimal import Decimal as D
import json

# Reuse R651's two-client interleaving. The table ping keeps the live version.
src=Path("r651.py").read_text().split('out={"basis":')[0]
assert src.count("BoundPing().visit(fn)")==1
src=src.replace("BoundPing().visit(fn)", '''
b[i+1]=ast.parse("_tool_meta_tick = getattr(client,'tool_meta_sent',None) != (st.tool_number,selected_table)").body[0]
guard.body.extend(ast.parse("client.tool_meta_sent=(st.tool_number,selected_table)").body)
''')
src=src.replace('load_tool_library=lambda:library','''
def load_tool_library():
    global library,_tool_table_version
    result=library
    if scenario=="in_read" and now_ms==2142 and _tool_table_version==1:
        library={"7":{"d":9}}
        _tool_table_version+=1
    return result
''')
exec(src)
async def run():
    asyncio.get_running_loop().run_in_executor=direct
    return {mode:await exercise(mode) for mode in ("mark","in_read")}
runs=asyncio.run(asyncio.wait_for(run(),2))
for key,r in runs.items():
    assert r["ping"]["A"][0]==[2108,1]
    assert r["meta"]["A"][:2]==[[0,6],[2142,8]]
    assert r["timing"]==[[2142,11],[2176,12]]
assert runs["in_read"]["meta"]["A"][-1]==[2176,9]

# A discrete envelope bit changes once near the end of the global hold.
def edge(at):
    base=None
    hold=0
    due=0
    sent=[]
    for t in range(0,2211,34):
        key=t>=at
        if t<2000:                   # full rate, no envelope comparison
            base=None
            continue
        changed=base is not None and base!=key
        if changed: hold=t+2000
        forced=base is None or t<hold
        if forced or t>=due-500/30:
            base=key
            due=t+200 if forced else due+200
            sent.append(t)
    return sent
edges={str(t):edge(t) for t in (1972,2006,2040)}
assert edges["1972"]==edges["2006"]==[2006,2210]
assert edges["2040"]==[2006,2040,2074,2108,2142,2176,2210]
x=D("0.0000199")
assert x<D("0.00002") and x*D(25400)>D("0.5")
print(json.dumps({"tool_A":{k:{"ping":v["ping"]["A"],"meta":v["meta"]["A"]} for k,v in runs.items()},
                  "sent_from_2000_ms":edges,"sample_in":str(x),"sample_um":str(x*D(25400))},indent=2))
```
