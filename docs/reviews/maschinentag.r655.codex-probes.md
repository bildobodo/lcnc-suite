# R655 · Nachprüfung von Werkzeugmetadaten und Trace an `158eda04`

[Ergebnisse](maschinentag.r655.codex-evidence.json) · [Review](maschinentag.review.md) · [Ausgangsprobe R654](maschinentag.r654.codex-probes.md)

```sh
probe_dir=$(mktemp -d)
git archive 158eda04 -- lcnc-gateway scripts test-fixtures examples | tar -x -C "$probe_dir"
for round in r654 r655
do
  sed -n '/^```python$/,/^```$/p' "docs/reviews/maschinentag.$round.codex-probes.md" | sed '1d;$d' > "$probe_dir/lcnc-gateway/$round.py"
done
py="$PWD/lcnc-gateway/.venv/bin/python3"
(cd "$probe_dir/lcnc-gateway" && HOME="$probe_dir" "$py" -B r655.py)
diff -u docs/reviews/maschinentag.r655.codex-evidence.json "$probe_dir/r655.json"
```

Die Sonde führt zuerst R654 unverändert aus. Die vollständigen Resultate stehen danach in `$probe_dir/actual.json`. Unter `r654` sind die früher auffälligen Fälle nochmals einzeln aufgeführt. Für die vier Werkzeugwechsel vergleicht die Sonde die Ergebnisse mit und ohne Delta.

Die zweite Serie verwendet den Dateileser und den Schleifenkörper von `158eda04` mit den eingesetzten Umgebungswerten aus R654. 320 Veröffentlichungen im Abstand von 34 ms und die produktive Wartezeit von 5 s erlauben zwei Wiederholungsfristen. Die Datei enthält anfangs Werkzeug 7 mit `oal=60`. In Takt 6 steigt die Version einmal und die Datei erhält den jeweiligen Testinhalt. Ab Takt 7 ist `oal=70` lesbar. `reads` zählt die Lesungen der Statusschleife, `recovered` stammt aus einer abschließenden unabhängigen Lesung. Die Fälle mit fehlendem Schlüssel und gültigem leerem Objekt dienen als Kontrolle für eine erfolgreiche Lesung ohne Geometrie.

`changed_by_control` enthält nur die gegenüber dem geprüften Kopf abweichenden Ergebnisse. In diesem Durchgang läuft eine zweite Fassung der Klasse ausschließlich im Speicher. Nur bei fehlendem Schlüssel liefert der Zugriff ein leeres Objekt. Der Typ wird anschließend für jeden Wert geprüft. Die Kontrolle ändert keine Produktdatei und simuliert weder Browser noch Maschine.

```python
from pathlib import Path
import json
src=Path("r654.py").read_text()
# First, the original R654 probe in full.
exec(compile(src,"r654.py","exec"))
release=json.loads(Path("../actual.json").read_text())
report={"r654":{k:release[k] for k in (
    "loop_root","loop_section","held_on","held_off","tools_return_True",
    "tools_equal_True","tools_stale_True")}}
assert all(release["tools_"+mode+"_True"]==release["tools_"+mode+"_False"]
           for mode in ("control","return","equal","stale"))
report["tool_delta_same"]=True
# Vary just the JSON body in tick 6 of the R654 loop_root case.
# Keep the actual 5 s retry interval and continue for over 10 seconds.
part=src[src.index("async def run("):src.index("async def main()")]
def change(a,b):
    global part
    assert part.count(a)==1,a
    part=part.replace(a,b)
change('i==6: path.write_text("[]")','i==6: path.write_text(json.dumps(body))')
change('if tools else 24','if tools else 320')
change('_TOOL_META_RETRY_S=g._TOOL_META_RETRY_S if tools else 0.1',
       '_TOOL_META_RETRY_S=g._TOOL_META_RETRY_S')
change('    result=dict(ticks=[k for k,_ in frames])',
       '    result=dict(sent_meta_at=[k for k,f in frames if "tool_meta" in f],stall_checks=len(stalls))')
exec(compile(part,"r655-inputs","exec"))
cases=dict(top_null=None,section_null={"/ini":None},missing={"/ini":{}},
           empty_object={"/ini":{"7":{}}},entry_null={"/ini":{"7":None}},
           entry_false={"/ini":{"7":False}},entry_list={"/ini":{"7":[]}},
           entry_number={"/ini":{"7":0}},entry_text={"/ini":{"7":""}})
async def sweep():
    global body
    answers={}
    for case,body in cases.items():
        answers[case]=await run("root")
    return answers
report["entry"]=asyncio.run(sweep())
# A control at the method boundary. The variant lives in memory only.
import inspect
cls=inspect.getsource(g._ToolMetaRead)
a="entry = lib.get(str(tool_number))"
b="entry = lib.get(str(tool_number), {})"
c="if entry is not None and not isinstance(entry, dict):"
assert cls.count(a)==cls.count(c)==1
cls=cls.replace(a,b).replace(c,"if not isinstance(entry, dict):")
scope=dict(vars(g))
exec(compile(cls,"r655-control","exec"),scope)
from types import FunctionType
# Bind the class methods to the same module globals as the original class
# so the probe's fake clock and temporary reader apply to both.
variant=scope["_ToolMetaRead"]
for name in ("read","due"):
    old=getattr(variant,name)
    setattr(variant,name,FunctionType(old.__code__,vars(g),name))
with patch.object(g,"_ToolMetaRead",variant):
    control=asyncio.run(sweep())
report["changed_by_control"]={k:v for k,v in control.items() if v!=report["entry"][k]}
Path("../r655.json").write_text(json.dumps(report,indent=2)+"\n")
```
