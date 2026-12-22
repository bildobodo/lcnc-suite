# R770 · Grenzwerte beim letzten Vergleich vor → Zero

Stand `48793bad24f28468d113af3f8c0bb44433727745`, 22. Dezember 2026.
Offline mit Fake-Bindung in einem Auszug des Commits. Die Fahrtaussagen
beziehen sich auf die ausgegebenen MDI-Zeilen. Kein eigener nativer Lauf.

## Neue Proben

Der lokale Quelltext von LinuxCNC 2.9.4 verwendet in
`src/emc/rs274ngc/rs274ngc_pre.cc:1915–1973`, `Interp::save_parameters`,
die C-Zahlenumgebung und `snprintf` mit `%f` für die Parameterwerte.
Die erste Probe verwendet dafür die lokale C-Bibliothek. Sie prüft
15 246 Zahlenpaare einschließlich beider Vorzeichen, exakter halber
Schritte und der direkt benachbarten Gleitkommazahlen. Sie prüft
sowohl den eingelesenen Stempel als auch die ungekürzten Zahlen.
Jede Zusage des Gateways lag innerhalb der Remap-Grenze von 1e−6.

Die zweite und dritte Probe greifen ein, sobald der Auftrag für → Zero
feststeht, unmittelbar vor dem Aufruf der echten `_cmd_blocking` im
Test. Sie führen STAT und Tabellenkopie gemeinsam nach. Der Vergleich
im Schreibfaden und die sichtbare Winkelangabe werden separat geprüft.

| Fall je X, Y und Z | Fälle | Anzeige | Ausgegebene MDI-Zeilen |
|---|---:|---|---|
| Späte Änderung von 0 auf ±8e−7 | 6 | zunächst A30, dann unbekannt | keine, Ablehnung mit `WCS_RECORD_REFUTED` |
| Unverändert, ±4e−7, 0,0078125 oder −0,0234375 | 12 | A30 | je einmal `O<go_to_zero> CALL [30.0000]` |

Alle drei Tests bestanden. Die Kontrollen prüfen das Schreiben und Lesen
derselben Zahl, keine Umrechnung zwischen Inch und Millimetern.

## Wiederholung

Den Block als `test_review770.py` neben `test_wcs_records_gateway.py` legen
und im Backend-venv aus `lcnc-gateway/` starten.

```sh
python3 -B -m pytest -p conftest -p no:cacheprovider -o addopts='' -q --tb=short test_review770.py
```

```python
import ctypes
import math
from unittest.mock import patch

import gateway_util as u
import test_wcs_records_gateway as h

CONTROLLER_RESTS = True


def written(x):
    buf = ctypes.create_string_buffer(64)
    n = ctypes.CDLL(None).snprintf(buf, ctypes.c_size_t(len(buf)), b"%f", ctypes.c_double(x))
    assert 0 < n < len(buf)
    return float(buf.value)


def test_file():
    # Exact half steps (even and odd), their neighbours, zero and larger rows.
    for base in (0., 0.0000005, 0.0078125, 0.0234375, 1.0000005, 12.3456785, 499.9999995):
        for sign in (-1., 1.):
            x = sign * base
            vals = [x+i*1e-7 for i in range(-15,16)]
            vals += [math.nextafter(x, d) for d in (-math.inf, math.inf)]
            rows = [(a, written(a)) for a in vals]
            for a, fa in rows:
                for b, fb in rows:
                    expected = fa == fb
                    assert u.wcs_record_fits({"x": fa}, {"x": b}) == expected
                    assert u.wcs_record_fits({"x": a}, {"x": b}) == expected
                    if expected:
                        assert abs(a-b) <= h.twp_prov["PROV_XYZ_EPS"]


class Last(h._Machine):
    def test_late_change(self):
        for i in range(3):
            for v in (-8e-7, 8e-7):
                self.run_case(i, 0., v, False)

    def test_in_cell(self):
        for i in range(3):
            for v in (-4e-7, 4e-7, 0.0078125, -0.0234375):
                self.run_case(i, v, v, True)

    def run_case(self, i, before, after, ok):
        k = "xyz"[i]
        self.params.update({5221: 0., 5222: 0., 5223: 0., 5221+i: before})
        self.stamp(1, {**h.AT30, k: before})
        self._show()
        self.gateway_starts()
        real = h.gateway._cmd_blocking
        seen = []

        async def just_before(conn, command, *args, **kw):
            if command.name == "mdi" and command.args[0].startswith("O<go_to_zero>"):
                seen.append(self.shown())
                self.params[5221+i] = after
                self._show()
                h.gateway._wcs_cache[0][k] = after
                seen.append(self.shown())
            return await real(conn, command, *args, **kw)

        with patch.object(h.gateway, "_cmd_blocking", just_before):
            reply, lines = self.zero()
        self.assertEqual(seen, [(30., False), (30., False) if ok else (None, True)])
        self.assertEqual(reply["ok"], ok, reply)
        if not ok:
            self.assertEqual(reply["error"], h.WCS_RECORD_REFUTED)
        self.assertEqual(lines, ["O<go_to_zero> CALL [30.0000]"] if ok else [])
```

## Wiederholte Prüfungen

Die Dateien der vorigen Runden bleiben unverändert. Aus [R767](maschinentag.r767.codex-probes.md)
laufen alle 13 Fälle, aus [R768](maschinentag.r768.codex-probes.md)
neun. Die zeitlich überholte Erwartung in `Plane::test_after` wird
durch die vier Zeitpunkte aus [R769](maschinentag.r769.codex-probes.md)
abgedeckt. Alle elf Fälle von R769 laufen mit. Zusammen 33 bestanden.
In den drei früher roten Fällen blieben #5232 bzw. #5252 auf −1,
`record not confirmed` wurde gemeldet und → Zero gab keine Zeile aus.

```sh
python3 -B -m pytest -p conftest -p no:cacheprovider -o addopts='' -q --tb=short -s \
  test_review769.py::Kept test_review769.py::Timed::test_before_remap \
  test_review769.py::Timed::test_after_remap test_review769.py::Timed::test_before_save \
  test_review769.py::Timed::test_after_save test_review767.py::Review \
  test_review767.py::Remap::test_boundary test_review767.py::After test_review768.py::Later \
  test_review768.py::Plane::test_before test_active768.py
```

Die zwölf Backend-Dateien ergaben 1131 bestandene Tests und 2425
bestandene Untertests. `git diff --check b86581a8..48793bad` war sauber.

```sh
python3 -B -m pytest -p conftest -p no:cacheprovider -o addopts='' -q --tb=short \
  test_wcs_records_gateway.py test_twp_prov.py test_twp_settle.py test_admission_fields.py \
  test_gateway_util.py test_coord_basis.py test_coord_gateway.py test_rfl_spindle_gateway.py \
  test_write_right.py test_g30.py test_toolsetter_basis.py test_console_guard.py
```
