#!/usr/bin/env python3
"""The operator's prompt page for the guided session (plan v2 §4: prompts out
of band, on a SECOND device — his phone): follows the session unit's journal,
shows the current step in German, refreshes itself every second. Text only:
no token, no machine data, nothing sent anywhere.
    python3 -I prompt_page.py --unit checks-guided --port 8765"""
import argparse
import html
import json
import re
import subprocess
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

STATE = {"step": None, "text": "Warte auf den Start der Sitzung …", "t": time.time(), "n": 0, "prev": [], "ended": False}
LOCK = threading.Lock()


def german(step: str, text: str) -> str:
    """The driver's prompt in German (the step decides; an unknown one stays English)."""
    mode = "EIN" if step.startswith("check") else "AUS"
    kind = re.sub(r"^(baseline|check)-", "", step)
    if step == "page":
        return ("Am MAC im Browser öffnen: <code>http://%HOST%:8000/</code> (Port <b>8000</b>, nicht 5173). "
                "Ist die Seite schon offen: <b>neu laden</b>. Nur dieser eine WebUI-Tab, Fenster im Vordergrund.")
    if step == "cap":
        m = re.search(r"setCollisionMaxSamples\((\d+)\)", text)
        n = m.group(1) if m else "?"
        return ("Konsole am Mac öffnen (Safari: Entwickler › JavaScript-Konsole einblenden; Chrome: Darstellung › "
                f"Entwickler › JavaScript-Konsole), eingeben:<br><code>__viewerDiag.setCollisionMaxSamples({n})</code><br>"
                "Enter drücken, dann die Konsole wieder <b>schließen</b>.")
    if kind == "sim":
        extra = " Warten, bis der Check läuft (Prozent in der Leiste unten)." if mode == "EIN" else ""
        return (f"Einstellungen (Zahnrad) › Geräte › dieses Gerät: Simulation <b>{mode}</b>, "
                f"dann Einstellungen schließen.{extra}")
    if kind == "idle":
        return "<b>40 Sekunden nichts anfassen</b> – keine Maus, keine Tasten, kein Dialog."
    if kind == "idle-end":
        return "Leerlauf vorbei – danke."
    if kind == "camera":
        return "Die <b>3D-Ansicht 25 Sekunden lang durchgehend ziehen</b> (Maustaste gedrückt halten und bewegen), dann loslassen."
    if kind == "dialog":
        return "<b>Einstellungen öffnen</b>, 25 Sekunden offen lassen ohne etwas anzufassen, dann <b>schließen</b>."
    if kind == "run-camera":
        return "Das Programm läuft: die <b>3D-Ansicht 25 Sekunden lang durchgehend ziehen</b>, dann loslassen."
    if kind == "pause":
        return "<b>EINMAL Pause</b> tippen (die Pause-Taste des Programms)."
    if kind == "abort":
        return "Das Programm läuft wieder: <b>EINMAL Abbruch</b> tippen."
    if step == "withdraw":
        return "Fertig: die Seite am Mac <b>neu laden</b>. Danke!"
    return html.escape(text)


SINCE = "now"


def follow(unit: str) -> None:
    j = subprocess.Popen(["journalctl", "--user", "-u", unit, "-f", "-o", "cat", "--since", SINCE],
                         stdout=subprocess.PIPE, text=True)
    pat = re.compile(r"^PROMPT (\S+): (.*)$")
    for line in j.stdout:
        m = pat.match(line.rstrip("\n"))
        if not m:
            continue
        with LOCK:
            if STATE["step"]:
                STATE["prev"] = ([STATE["text"]] + STATE["prev"])[:3]
            STATE.update(step=m.group(1), text=german(m.group(1), m.group(2)), t=time.time(), n=STATE["n"] + 1, ended=False)


def watch_end(unit: str) -> None:
    seen = False
    while True:
        active = subprocess.run(["systemctl", "--user", "is-active", "-q", unit]).returncode == 0
        seen = seen or active
        with LOCK:
            STATE["ended"] = seen and not active
        time.sleep(2)


PAGE = """<!doctype html><html lang="de"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1"><title>Sitzung</title>
<style>body{font-family:-apple-system,system-ui,sans-serif;margin:16px;background:#111;color:#eee}
#n{color:#9a9;font-size:14px}#t{font-size:26px;line-height:1.35;margin:14px 0}#age{color:#aaa;font-size:15px}
code{background:#333;padding:2px 6px;border-radius:4px;font-size:18px;word-break:break-all}
#prev{color:#777;font-size:14px;margin-top:24px}.end{color:#fc6}
.cp{font-size:18px;margin:8px 0 8px 10px;padding:8px 16px;border-radius:6px;border:0;background:#2d6cdf;color:#fff;cursor:pointer}
body{user-select:text;-webkit-user-select:text}</style></head><body>
<div id="n"></div><div id="t">…</div><div id="age"></div><div id="prev"></div>
<script>
let key=null;
function copyText(t,btn){let ok=false;
 const ta=document.createElement('textarea');ta.value=t;ta.style.position='fixed';ta.style.top='0';ta.style.opacity='0';
 document.body.appendChild(ta);ta.focus();ta.select();try{ok=document.execCommand('copy');}catch(e){}ta.remove();
 if(!ok&&navigator.clipboard){navigator.clipboard.writeText(t).then(()=>{btn.textContent='Kopiert ✓';});return;}
 btn.textContent=ok?'Kopiert ✓':'Markieren + ⌘C';}
function addCopy(root){root.querySelectorAll('code').forEach(c=>{const b=document.createElement('button');
 b.textContent='Kopieren';b.className='cp';b.onclick=()=>copyText(c.textContent,b);c.after(b);});}
async function tick(){try{const r=await fetch('/state',{cache:'no-store'});const s=await r.json();
const k=s.n+'|'+s.ended;
if(k!==key){key=k;
document.getElementById('n').textContent=s.ended?'Sitzung beendet':('Schritt '+s.n+(s.step?(' · '+s.step):''));
const t=document.getElementById('t');t.innerHTML=s.text.replaceAll('%HOST%',location.hostname);t.className=s.ended?'end':'';addCopy(t);
document.getElementById('prev').innerHTML=s.prev.map(x=>'· '+x.replaceAll('%HOST%',location.hostname)).join('<br>');}
document.getElementById('age').textContent='seit '+Math.round(s.age)+' s';}
catch(e){document.getElementById('age').textContent='keine Verbindung …';}}
setInterval(tick,1000);tick();</script></body></html>"""


class H(BaseHTTPRequestHandler):
    def do_GET(self):
        if self.path.startswith("/state"):
            with LOCK:
                body = json.dumps({**STATE, "age": time.time() - STATE["t"]}).encode()
            ctype = "application/json"
        else:
            body, ctype = PAGE.encode(), "text/html; charset=utf-8"
        self.send_response(200)
        self.send_header("Content-Type", ctype)
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *a):
        pass


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--unit", default="checks-guided")
    ap.add_argument("--port", type=int, default=8765)
    ap.add_argument("--since", default="now")
    a = ap.parse_args()
    global SINCE
    SINCE = a.since
    threading.Thread(target=follow, args=(a.unit,), daemon=True).start()
    threading.Thread(target=watch_end, args=(a.unit,), daemon=True).start()
    ThreadingHTTPServer(("0.0.0.0", a.port), H).serve_forever()


if __name__ == "__main__":
    main()
