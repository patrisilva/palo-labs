from __future__ import annotations

import contextlib
import io
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
import xml.etree.ElementTree as ET

import load_firewall_config


def response(xml: str) -> ET.Element:
    return ET.fromstring(xml)


class LoadFirewallConfigTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp_dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp_dir.cleanup)
        self.config_path = Path(self.temp_dir.name) / "firewall.xml"
        self.config_path.write_text("<config><shared /></config>", encoding="utf-8")
        self.settings = {
            "firewall": "192.0.2.10",
            "palo_username": "admin",
            "palo_password": "not-printed",
            "config_file": str(self.config_path),
        }

    def test_import_load_commit_and_wait_for_success(self) -> None:
        api_responses = iter(
            [
                response('<response status="success"><result><key>api-token</key></result></response>'),
                response('<response status="success"><result /></response>'),
                response('<response status="success"><result /></response>'),
                response('<response status="success"><result><job>42</job></result></response>'),
                response(
                    '<response status="success"><result><jobs><job><status>FIN</status>'
                    "<result>OK</result></job></jobs></result></response>"
                ),
            ]
        )
        calls: list[tuple[dict[str, str], tuple[str, bytes] | None]] = []

        def fake_api_post(_host, fields, *, context, upload=None):
            calls.append((fields, upload))
            return next(api_responses)

        output = io.StringIO()
        with patch.object(load_firewall_config, "api_post", side_effect=fake_api_post):
            with contextlib.redirect_stdout(output):
                load_firewall_config.run(self.settings, insecure=False, yes=True, timeout=1)

        self.assertEqual(len(calls), 5)
        self.assertEqual(calls[1][1], ("firewall.xml", self.config_path.read_bytes()))
        loaded_config = ET.fromstring(calls[2][0]["cmd"])
        self.assertEqual(loaded_config.findtext("config/from"), "firewall.xml")
        self.assertEqual(calls[3][0]["type"], "commit")
        self.assertEqual(calls[4][0]["cmd"], "<show><jobs><id>42</id></jobs></show>")
        self.assertIn("committed successfully", output.getvalue())
        self.assertNotIn(self.settings["palo_password"], output.getvalue())
        self.assertNotIn("api-token", output.getvalue())

    def test_requires_confirmation_before_any_api_call(self) -> None:
        with (
            patch.object(load_firewall_config.sys, "stdin", io.StringIO("")),
            patch.object(load_firewall_config, "api_post") as api_post,
            contextlib.redirect_stdout(io.StringIO()),
        ):
            with self.assertRaisesRegex(load_firewall_config.ScriptError, "Run interactively"):
                load_firewall_config.run(self.settings, insecure=True, yes=False, timeout=1)

        api_post.assert_not_called()


if __name__ == "__main__":
    unittest.main()
