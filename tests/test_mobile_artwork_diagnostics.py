"""Artwork diagnostics are bounded, deduplicated and cannot dispatch commands."""
from collections import deque
import json
import unittest
from types import SimpleNamespace as NS
from unittest.mock import MagicMock, patch

from trading_helper.remote_control import MobileServer


class MobileArtworkDiagnosticsTests(unittest.TestCase):
    def test_decode_report_is_logged_once_without_device_secret_or_commands(self):
        sock = NS(_mobile_messages=deque(maxlen=31), close=MagicMock())
        # SimpleNamespace is unhashable: use an ordinary object for the socket key.
        sock = type("Socket", (), vars(sock))()
        server = NS(sockets={sock: "private-device-id"}, store=NS(authorized=lambda _: True),
                    pip_active=False, pip_silent=False, command=MagicMock(), send=MagicMock())
        art = dict(version="0123456789ab", loaded=True, failed=False, width=256, height=256,
                   metadata=True, meta_failed=False, hidden=False, page="pip")
        payload = dict(type="pip_artwork", on=False, active=True, artwork=art)
        with patch("trading_helper.pip_diag.note") as note:
            MobileServer._message(server, sock, json.dumps(payload))
            MobileServer._message(server, sock, json.dumps(payload))
        calls = [c for c in note.call_args_list if c.args[0] == "phone_artwork"]
        self.assertEqual(len(calls), 1)
        self.assertEqual(calls[0].kwargs["width"], 256)
        self.assertNotIn("private-device-id", str(calls[0]))
        server.command.emit.assert_not_called()

    def test_unexpected_fields_do_not_enter_the_artwork_log(self):
        sock = type("Socket", (), {"_mobile_messages": deque(maxlen=31), "close": MagicMock()})()
        server = NS(sockets={sock: "device"}, store=NS(authorized=lambda _: True),
                    pip_active=False, pip_silent=False, command=MagicMock(), send=MagicMock())
        with patch("trading_helper.pip_diag.note") as note:
            MobileServer._message(server, sock, json.dumps(dict(type="pip_artwork", artwork={"secret": "do-not-log"})))
        self.assertFalse(any(c.args[0] == "phone_artwork" for c in note.call_args_list))
        server.command.emit.assert_not_called()
