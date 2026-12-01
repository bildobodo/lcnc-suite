"""R556 independent opposite ordering: reconcile is the older read, get_settings the newer one."""
import asyncio
import json
import threading
from pathlib import Path
from unittest.mock import patch
from test_settings_reconcile import _RouteCase, _hello, _save, _frames, _settings_wire, TOK_A, TestClient, gateway

class TestReverseSettingsOrder(_RouteCase):
    def test_reconcile_read_then_newer_get_settings(self):
        held, release = threading.Event(), threading.Event()
        real = gateway._read_settings_view
        async def reading(dev):
            view = await real(dev)
            held.set()
            while not release.is_set():
                await asyncio.sleep(.005)
            return view
        with TestClient(gateway.app) as http, http.websocket_connect('/ws') as ws:
            dev = _hello(ws, TOK_A, 'codex-r556-reverse')['device']['id']
            _save(self.store, dev, False)
            _frames(ws, .5)
            c = next(c for c in gateway._clients.values() if c.device_id == dev)
            ws.send_json({'cmd':'tab_visibility','hidden':True,'epoch':1})
            _frames(ws, .1)
            self.assertTrue(c.hidden)
            with patch.object(gateway, '_read_settings_view', reading):
                _save(self.store, dev, True)
                self.assertTrue(held.wait(3))
                self.assertTrue(c.settings_lock.locked())
                try:
                    _save(self.store, dev, False)
                    ws.send_json({'cmd':'get_settings'})
                    during, _ = _frames(ws, .3)
                    self.assertEqual(_settings_wire(during), [])
                finally:
                    release.set()
                after, closed = _frames(ws, 1.5)
                result = {'wire': _settings_wire(during + after), 'closed':closed,
                          'booked_version':c.settings_ver, 'store_version':self.store.version,
                          'settings_queued':c.settings_queued, 'hidden':c.hidden,
                          'store_enabled':gateway.settings_view(dev)['settings']['simulation']['enabled']}
                Path('/tmp/codex-r556-review/reverse-order.json').write_text(json.dumps(result,indent=2)+'\n')
                self.assertEqual(result['wire'], [('settings_changed',True),('settings_init',False)])
                self.assertEqual(c.settings_ver,self.store.version)
                self.assertFalse(closed)
                self.assertEqual(c.settings_queued,0)
                self.assertFalse(json.loads(c.settings_sent)['settings']['simulation']['enabled'])
