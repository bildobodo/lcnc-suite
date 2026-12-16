# R692 · Stiller Client während des Schließens

16. Dezember 2026. Stand `f274ccf5` im Vergleich zu `3cb54128` und
`af43e91f`. Lokale temporäre Kopien mit Fake-Bindung. Kein Zugriff auf
eine Maschine oder die LAN-Sim.

## Rücknahme und Gegenprobe

`git diff af43e91f..f274ccf5` betrifft nur `docs/decisions.md`,
`lcnc-gateway/test_admission_fields.py` und einen Kommentar in
`lcnc-gateway/gateway.py`. Der Vergleich der beiden Gateway-Dateien mit
`ast.dump(ast.parse(...))` ergibt Gleichheit. `git diff --check` über
`c6ecb81d..f274ccf5` ist sauber. Der eingesehene Nachweis
`~/gate-tmp/rg-adm-12.json` nennt diese Basis und diesen Kopf und meldet PASS.

In `lcnc-gateway` lief die folgende Auswahl mit den sechs übernommenen
Probedateien aus R687–R690. Ergebnis 119 Tests und sechs Untertests grün.

```sh
python3 -I -B -m pytest -q -p no:cacheprovider -o addopts= --tb=short \
  test_r687.py test_xyz687.py test_r688.py test_r689.py test_r690.py test_r690_sl.py \
  test_admission_fields.py test_ws_lifecycle.py \
  test_device_profiles.py::TestDeviceBinding::test_save_device_binds_this_tab_and_every_tab_of_the_browser
```

Für die Gegenprobe blieb der neue Test in einer zweiten Kopie stehen.
Nur `gateway.py` kam aus `3cb54128`. Der Einzelaufruf von
`test_admission_fields.py::TestServerSideEnd::test_a_silent_client_counts_until_its_close_returned`
fällt in Zeile 844 mit `[] != ['heartbeat timeout']`. Der Client war
bereits ausgetragen, obwohl die Probe das Schließen noch nicht freigegeben
hatte. Der Test belegt die Abgrenzung zur kürzeren Frist. Er legt keine
Dauer für das Schließen durch die WebSocket-Bibliothek fest.

## Nachrichten nach der Endentscheidung

Eigene Gegenprobe mit unveränderter Heartbeat-Frist, 1 PASS in 3,34 s.
Der Test hält den Aufruf von `WebSocket.close` vor dem eigentlichen
Schließen an. Erst dann liefert der TestClient die vier Nachrichten.
Damit lässt sich der Worker unabhängig davon prüfen, welche Nachrichten
ein realer Transport während des Schließens noch ausliefert.

| Nachricht | Beobachtung vor Freigabe des Close |
|---|---|
| Arm an | Einmal als verworfen verzeichnet, durchgehend unscharf |
| MDI | Einmal als verworfen verzeichnet, kein Handleraufruf |
| Jog-Stopp | Handler einmal aufgerufen, Antwort an `_client_reply` |
| Arm aus | Antwort an `_client_reply`, Verbindung bleibt unscharf |

Der Client blieb bis zur Freigabe gelistet. Danach genau ein Close mit
1000 und „Heartbeat timeout“, `ws.disconnect`, keine Clients mehr.
Die Probe prüft die Übergabe der Antworten im Gateway. Die Zustellung an
einen Browser und eine reale Stoppwirkung sind damit nicht gemessen.

Den Block als `lcnc-gateway/test_r692.py` in einer temporären Kopie
ablegen. In diesem Verzeichnis mit der Python-Umgebung des Gateways
`python3 -I -B -m pytest -q -p no:cacheprovider -o addopts= test_r692.py`
ausführen.

```python
import asyncio
import threading
from unittest.mock import patch

import test_ws_command_worker as w

g = w.gateway


def test_late():
    entering, release, returned = (threading.Event() for _ in range(3))
    close, reply = g.WebSocket.close, g._client_reply
    begun, replies, codes = [], [], []

    async def slow(ws, code=1000, reason=None):
        codes.append((code, reason))
        entering.set()
        try:
            assert await asyncio.to_thread(release.wait, 8)
        finally:
            await close(ws, code=code, reason=reason)
            returned.set()

    async def handle(msg, armed, conn_key=None):
        begun.append((msg["cmd"], armed))
        return {"ok": True}

    def remember(c, frame, *args, **kwargs):
        if frame.get("req_id"):
            replies.append(frame["req_id"])
        return reply(c, frame, *args, **kwargs)

    with w._Harness() as h, patch.object(g.WebSocket, "close", slow), \
            patch.object(g, "_client_reply", remember), w.TestClient(g.app) as client:
        g.handle_command = handle
        with client.websocket_connect("/ws") as ws:
            try:
                assert entering.wait(6)
                c, = g._clients.values()
                assert c.ending == "heartbeat timeout" and not c.armed
                ws.send_json({"cmd": "arm", "armed": True, "req_id": "on"})
                assert h.wait_tag("ws.arm_dropped_on_disconnect")
                ws.send_json({"cmd": "mdi", "text": "late", "req_id": "mdi"})
                drops = lambda: [name for f in h.tags("ws.command_dropped_on_disconnect")
                                 for name in f["cmds"]]
                assert w._until(lambda: len(drops()) == 2)
                ws.send_json({"cmd": "jog_stop", "axis": 0, "req_id": "stop"})
                assert w._until(lambda: "stop" in replies)
                ws.send_json({"cmd": "arm", "armed": False, "req_id": "off"})
                assert w._until(lambda: "off" in replies)
                assert drops() == ["arm", "mdi"] and replies == ["stop", "off"]
                assert begun == [("jog_stop", False)]
                assert not c.armed and not h.tags("safety.explicit_armed")
                assert list(g._clients.values()) == [c] and not returned.is_set()
            finally:
                release.set()
            assert returned.wait(3)
        assert h.wait_tag("ws.disconnect") and not g._clients
        assert codes == [(1000, "Heartbeat timeout")]
```

## Was die Zeitmessung erfasst

Die vorhandene lokale Probe
`~/claude-work/admission/evict-probes/test_evict_probe.py:15,30,36–41`
betreibt uvicorn mit einem lesenden, stummen Peer und ersetzt `_hal_send`
durch einen Mitschrieb. Sie wertet den ersten Aufruf mit
`connected=False` aus. Bei leerer Clientliste führt der Pfad über
`gateway.py:19945,20051` und die Wiederverbindungsfrist zu
`_hal_send({"connected": False, "heartbeat": False})` in Zeile 1149.
Die Werte 26,2 s und 16,7 s stammen aus Claudes Messreihe. Ein
Empfang in HAL oder der Eintritt eines E-Stop wurde dort nicht erfasst.
