import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from datetime import UTC, date, datetime
from html import unescape
from pathlib import Path
from unittest.mock import patch

from apex import create_app
from apex.events import parse_event
from apex.ledger import ChainBroken, Ledger
from apex.review import build_review
from apex.review_export import make_bundle, read_bundle, verify_bundle


END = date(2024, 3, 10)
KEY = "k" * 32
OPERATOR = "d" * 32
INGEST = "i" * 32


class WeeklyReviewTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.directory = Path(directory.name)
        self.ledger = Ledger(self.directory / "calls.sqlite3", KEY.encode())
        self.ledger.initialize()

    def add_call(self, call_id, at, cost=None, **fields):
        payload = {
            "call_id": call_id, "occurred_at": at, "cost_usd": cost,
            "provider": "alpha", "model": "small", "agent": "writer", "status": "succeeded",
            **fields,
        }
        entry, _, _ = self.ledger.append(parse_event(payload))
        return entry.sequence

    def review(self):
        return build_review(self.ledger.snapshot().entries, END)

    def operator_client(self):
        env = {
            "APEX_DB_PATH": str(self.ledger.path), "APEX_SIGNING_KEY": KEY,
            "APEX_DASHBOARD_TOKEN": OPERATOR, "APEX_INGEST_TOKEN": INGEST,
        }
        with patch.dict(os.environ, env):
            app = create_app()
        app.testing = True
        return app.test_client()

    def test_utc_boundaries_and_price_precision(self):
        self.add_call("too-old", "2024-02-25T23:59:59Z", "99")
        self.add_call("prior-start", "2024-02-25T19:00:00-05:00", "0.000000009")
        self.add_call("prior-end", "2024-03-04T00:59:59+01:00", "0.000000007", agent="retired")
        self.add_call("new-start", "2024-03-03T19:00:00-05:00", "0.000000001",
                      cost_source="estimated", fibcatch_verdict="WARN")
        self.add_call("new-end", "2024-03-10T19:59:59.999999-04:00", "0.000000002")
        self.add_call("missing-price", "2024-03-07T00:00:00Z", status="failed",
                      fibcatch_verdict="FAIL")
        self.add_call("too-new", "2024-03-10T20:00:00-04:00", "99")
        report = self.review()
        self.assertEqual((report["previous_start"], report["previous_end"],
                          report["start"], report["end"]),
                         ("2024-02-26", "2024-03-03", "2024-03-04", "2024-03-10"))
        expected = {"calls": 3, "priced": 2, "estimated": 1, "unpriced": 1, "known_nanos": 3,
                    "failed": 1, "reviewed": 2, "pass": 0, "warn": 1, "fail": 1,
                    "flagged_priced": 1, "flagged_known_nanos": 1}
        for field, value in expected.items():
            with self.subTest(field=field):
                self.assertEqual(report["current"][field], value)
        self.assertEqual(report["previous"]["calls"], 2)
        self.assertEqual(report["change_nanos"], -13)
        agents = {row["agent"]: row for row in report["agents"]}
        self.assertEqual(agents["retired"]["current"]["calls"], 0)
        self.assertEqual(agents["retired"]["change_nanos"], -7)
        self.assertEqual(agents["writer"]["change_nanos"], -6)
        self.assertEqual([r["call_id"] for r in report["flagged"]], ["missing-price", "new-start"])

    def test_distinguishes_empty_unpriced_and_free(self):
        self.assertEqual(self.review()["current"]["known_nanos"], 0)
        self.add_call("unknown-model", "2024-03-07T00:00:00Z", model="unknown")
        unpriced = self.review()
        self.assertIsNone(unpriced["current"]["known_nanos"])
        self.assertIsNone(unpriced["change_nanos"])
        self.assertEqual(unpriced["models"], [])

        self.add_call("free-z", "2024-03-07T13:00:00Z", "0", provider="zeta")
        self.add_call("free-a", "2024-03-07T14:00:00Z", "0", provider="alpha")
        report = self.review()
        self.assertEqual(report["current"]["known_nanos"], 0)
        self.assertEqual(report["current"]["reviewed"], 0)
        self.assertEqual([item["provider"] for item in report["models"]], ["alpha", "zeta"])

    def test_flags_use_severity_event_time_and_sequence_with_a_limit(self):
        for i in range(11):
            self.add_call(f"warn-{i}", "2024-03-09T12:00:00Z", fibcatch_verdict="WARN")
        self.add_call("late-received", "2024-03-08T12:00:00Z", fibcatch_verdict="WARN")
        self.add_call("failure", "2024-03-04T00:00:00Z", fibcatch_verdict="FAIL")
        report = self.review()
        self.assertEqual(len(report["flagged"]), 10)
        self.assertEqual([row["call_id"] for row in report["flagged"]],
                         ["failure"] + [f"warn-{i}" for i in range(10, 1, -1)])
        self.assertEqual(report["current"]["warn"], 12)
        self.assertIsNone(report["current"]["flagged_known_nanos"])
        self.add_call("older-priced-flag", "2024-03-04T00:00:00Z", "0.000000013",
                      fibcatch_verdict="WARN")
        updated = self.review()
        self.assertEqual(updated["flagged"], report["flagged"])
        self.assertEqual(updated["current"]["flagged_known_nanos"], 13)
        self.assertEqual(updated["current"]["flagged_priced"], 1)

    def test_operator_access_and_receipt_drilldown(self):
        sequence = self.add_call("inspect-me", "2024-03-10T20:00:00Z", fibcatch_verdict="FAIL")
        client = self.operator_client()
        for path in ("/review", "/api/v1/review"):
            with self.subTest(path=path):
                self.assertEqual(client.get(path).status_code, 401)
                self.assertEqual(client.get(path, headers={"Authorization": f"Bearer {INGEST}"}).status_code, 401)
        page = client.get("/review?end=2024-03-10", auth=("operator", OPERATOR))
        self.assertEqual(page.status_code, 200)
        self.assertIn(f'href="/ledger/{sequence}"', page.get_data(as_text=True))
        receipt = client.get(f"/ledger/{sequence}", auth=("operator", OPERATOR))
        self.assertIn("inspect-me", receipt.get_data(as_text=True))
        for value in ("2024-02-30", datetime.now(UTC).date().isoformat(), "0001-01-01"):
            with self.subTest(value=value):
                self.assertEqual(client.get("/review", query_string={"end": value},
                                            auth=("operator", OPERATOR)).status_code, 400)

    def test_demo_review_is_reachable_without_credentials(self):
        with patch("apex.demo.seed_demo"):
            app = create_app(demo=True)
        self.addCleanup(app.extensions["demo_dir"].cleanup)
        app.testing = True
        client = app.test_client()
        self.assertIn('href="/review"', client.get("/").get_data(as_text=True))
        review = client.get("/review")
        self.assertEqual(review.status_code, 200)
        self.assertIn("Sample data", review.get_data(as_text=True))

    def test_export_verifies_after_late_call_and_rejects_changed_file(self):
        sequence = self.add_call("original", "2024-03-10T12:00:00Z", "1.000000001")
        client = self.operator_client()
        page = client.get("/review", query_string={"end": END.isoformat()}, auth=("operator", OPERATOR))
        link = re.search(r'href="(/api/v1/review\?[^"]+)"', page.get_data(as_text=True))
        self.assertIsNotNone(link)
        self.assertIn("at=" + self.ledger.snapshot().head.signature, unescape(link.group(1)))
        self.add_call("late", "2024-03-07T00:00:00Z", "2")
        response = client.get(unescape(link.group(1)), auth=("operator", OPERATOR))
        self.assertEqual(response.status_code, 200)
        self.assertIn("attachment", response.headers["Content-Disposition"])
        bundle = response.get_json()
        self.assertEqual(bundle["checkpoint"]["sequence"], sequence)
        self.assertEqual(bundle["report"]["current"]["known_nanos"], 1_000_000_001)
        self.assertEqual(bundle["report"]["current"]["calls"], 1)
        stale = {"end": END.isoformat(), "sequence": sequence, "at": "0" * 64}
        self.assertEqual(client.get("/api/v1/review", query_string=stale,
                                    auth=("operator", OPERATOR)).status_code, 409)
        self.add_call("later-still", "2024-03-09T00:00:00Z", "3")
        path = self.directory / "review.json"
        path.write_text(json.dumps(bundle), encoding="utf-8")
        command = [sys.executable, "-m", "apex", "verify-review", str(path)]
        env = dict(os.environ, APEX_DB_PATH=str(self.ledger.path), APEX_SIGNING_KEY=KEY)
        result = subprocess.run(command, cwd=Path(__file__).resolve().parents[1], env=env,
                                capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        bundle["report"]["current"]["calls"] = True
        path.write_text(json.dumps(bundle), encoding="utf-8")
        result = subprocess.run(command, cwd=Path(__file__).resolve().parents[1], env=env,
                                capture_output=True, text=True)
        self.assertNotEqual(result.returncode, 0)
        self.assertNotIn("Traceback", result.stderr)

    def test_genesis_export_pin_verifies_after_append_and_future_sequence_fails(self):
        genesis = self.ledger.snapshot().head
        self.add_call("first", "2024-03-09T12:00:00Z", "4")
        client = self.operator_client()
        query = {"end": END.isoformat(), "sequence": 0, "at": genesis.signature}
        response = client.get("/api/v1/review", query_string=query, auth=("operator", OPERATOR))
        self.assertEqual(response.status_code, 200)
        bundle = response.get_json()
        self.assertEqual(bundle["report"]["current"]["calls"], 0)
        self.assertEqual(verify_bundle(self.ledger, bundle), genesis)
        beyond_head = {"end": END.isoformat(), "sequence": 2}
        self.assertEqual(client.get("/api/v1/review", query_string=beyond_head,
                                    auth=("operator", OPERATOR)).status_code, 409)

    def test_verification_rejects_rollback_other_ledger_and_ambiguous_json(self):
        self.add_call("first", "2024-03-04T00:00:00Z", "1")
        older = self.directory / "older.sqlite3"
        shutil.copyfile(self.ledger.path, older)  # All ledger connections are closed here.
        self.add_call("second", "2024-03-05T00:00:00Z", "2")
        bundle = make_bundle(self.ledger.snapshot(), END, self.ledger.signing_key)
        other = Ledger(self.directory / "other.sqlite3", self.ledger.signing_key)
        other.initialize()
        for ledger in (Ledger(older, self.ledger.signing_key), other):
            with self.subTest(ledger=ledger.path), self.assertRaises(ChainBroken):
                verify_bundle(ledger, bundle)
        with self.assertRaises(ValueError):
            read_bundle('{"report":{"end":"2024-03-10","end":"2024-03-11"}}')


if __name__ == "__main__":
    unittest.main()
