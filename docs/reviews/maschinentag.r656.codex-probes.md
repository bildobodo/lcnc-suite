# R656 · Nachprüfung des Eintrags `null` an `aecb2bdd`

[Ergebnisse](maschinentag.r656.codex-evidence.json) · [Review](maschinentag.review.md) · [Ausgangsprobe R655](maschinentag.r655.codex-probes.md)

```sh
probe_dir=$(mktemp -d)
git archive aecb2bdd -- lcnc-gateway scripts test-fixtures examples | tar -x -C "$probe_dir"
for round in r654 r655 r656
do
  sed -n '/^```python$/,/^```$/p' "docs/reviews/maschinentag.$round.codex-probes.md" | sed '1d;$d' > "$probe_dir/lcnc-gateway/$round.py"
done
cp docs/reviews/maschinentag.r655.codex-evidence.json "$probe_dir/r655-evidence.json"
py="$PWD/lcnc-gateway/.venv/bin/python3"
(cd "$probe_dir/lcnc-gateway" && HOME="$probe_dir" "$py" -B r656.py)
diff -u docs/reviews/maschinentag.r656.codex-evidence.json "$probe_dir/r656.json"
```

Die Sonde verwendet den Prüflauf von R655 bis zur damaligen Kontrollvariante. Sie prüft die ausgewählten R654-Ergebnisse und vergleicht für alle neun Formen den aktuellen Stand mit R655. Für jede Form läuft die Statusschleife mit JSON und Msgpack, jeweils mit und ohne Delta. Die Datei wechselt in Takt 6 einmal die Version und ist ab Takt 7 wieder lesbar. Bei 34 ms je Veröffentlichung endet die Wartezeit von fünf Sekunden erstmals in Takt 154. Die Probe zählt auch die Timeout-Prüfungen über alle 320 Takte.

Die Gegenprobe führt nur im Speicher die frühere Ausnahme für `None` wieder ein. Sie verwendet dieselbe Uhr für die Berechnung und die Prüfung der Fälligkeit. Die Ergebnisse aller neun Formen stimmen dann wieder mit dem alten Stand überein. Die Produktdateien bleiben unverändert.

Im separaten Offline-Testlauf im Archiv mit temporärem HOME bestanden 34 Tests und 12 Untertests. 47 Tests lagen außerhalb der Auswahl.

```text
python3 -B -m pytest -p no:cacheprovider -o addopts='' -q test_quiet_send.py test_tool_store.py -k 'TheToolMetaRead or TheMarkedRead or tool_meta or wrong_form or another_tool or sent_fallback or test_tool_store'
```

```python
from pathlib import Path
import json
# The first half exercises the original gateway. Omit the R655 in-memory fix.
src655 = Path("r655.py").read_text().split("# A control at the method boundary.")[0]
exec(compile(src655,"r655-baseline","exec"))
old = json.loads(Path("../r655-evidence.json").read_text())
assert report["r654"] == old["r654"]
assert report["tool_delta_same"] is True
def as_json(value):
    return json.loads(json.dumps(value))  # tuple marks become JSON arrays
current = as_json(report["entry"])
changed = {k:v for k,v in current.items() if v != old["entry"][k]}
assert list(changed) == ["entry_null"]
assert changed == old["changed_by_control"]
assert current["entry_null"]["reads"] == [0,6,154]
assert current["entry_null"]["values"] == [60,70]
assert current["entry_null"]["stall_checks"] == 320
assert current["entry_null"]["errors"] == 1
for k in ("missing","empty_object"):
    assert current[k]["reads"] == [0,6] and current[k]["errors"] == 0
async def formats():
    global body
    result = {}
    for wire in ("msgpack","json"):
        for delta in (True,False):
            for case,body in cases.items():
                probe=await run("root",wire,delta)
                assert as_json(probe) == current[case], (wire,delta,case,probe)
            result[f"{wire}_delta_{delta}"]=len(cases)
    return result
checked = asyncio.run(formats())
# Reintroduce only the old None exception in memory. Use the same global
# clock, trace and temp file reader for this control.
import inspect
from types import FunctionType
cls = inspect.getsource(g._ToolMetaRead)
line = "if not isinstance(entry, dict):"
assert cls.count(line) == 1
scope = dict(vars(g))
exec(compile(cls.replace(line,"if entry is not None and not isinstance(entry, dict):"),
             "null-mutant","exec"),scope)
mutant = scope["_ToolMetaRead"]
mutant.due = g._ToolMetaRead.due
mutant.read = FunctionType(mutant.read.__code__, vars(g), "read")
with patch.object(g,"_ToolMetaRead",mutant):
    red = asyncio.run(sweep())
assert as_json(red) == old["entry"]
result = dict(previous_probes_match=True,checked=checked,
              changed=list(changed),entry_null=current["entry_null"],
              missing=current["missing"],empty_object=current["empty_object"],
              mutant_null=red["entry_null"])
Path("../r656.json").write_text(json.dumps(result,indent=2)+"\n")
```
