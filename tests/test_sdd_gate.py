"""End-to-end unit tests for SDD Gate Always-On engine."""

from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from sdd_gate.auditor import audit_repo, scaffold_repo
from sdd_gate.cli import main, parse_numbered_answers
from sdd_gate.db import connect, enqueue_outbox
from sdd_gate.telegram_outbox import flush_outbox


class SddGateTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.db_path = self.root / "sdd_gate.db"
        self.env_path = self.root / ".env"
        self.env_path.write_text("TELEGRAM_BOT_TOKEN=dummy\nTELEGRAM_HOME_CHANNEL=1008088231\n", encoding="utf-8")
        self.repo = self.root / "demo-app"
        self.repo.mkdir()

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_gate_blocks_before_spec_and_opens_after_questionnaire(self) -> None:
        rc = main(["--db", str(self.db_path), "--env-file", str(self.env_path), "check", "--repo", str(self.repo)])
        self.assertEqual(rc, 1)

        rc_start = main([
            "--db", str(self.db_path),
            "--env-file", str(self.env_path),
            "start", "--name", "demo-app", "--repo", str(self.repo), "--kind", "agent", "--no-send",
        ])
        self.assertEqual(rc_start, 0)

        answers = {
            "problem": "Automatizar triagem de chamados.",
            "audience": "Equipe tecnica IDT.",
            "scope": "MVP: webhook + fila + alerta.",
            "stack": "Python 3 + SQLite.",
            "security": "Token em .env.",
            "acceptance": "pytest verde.",
            "always_on": "Inbox, Timer 15m, Memory SQLite, Gate Telegram, Outbox.",
        }
        rc_ans = main([
            "--db", str(self.db_path),
            "--env-file", str(self.env_path),
            "answer", "--repo", str(self.repo),
            "--answers-json", json.dumps(answers),
            "--auto-approve", "--no-send",
        ])
        self.assertEqual(rc_ans, 0)

        self.assertTrue((self.repo / "SPEC.md").is_file())
        self.assertTrue((self.repo / "TASKS.md").is_file())
        self.assertTrue((self.repo / ".gitignore").is_file())

        rc_after = main(["--db", str(self.db_path), "--env-file", str(self.env_path), "check", "--repo", str(self.repo)])
        self.assertEqual(rc_after, 0)

    def test_parse_numbered_telegram_reply(self) -> None:
        reply = (
            "1. Painel de monitoramento\n"
            "2. Time de suporte no Kali\n"
            "3. Status + logs, sem billing\n"
            "4. FastAPI privado\n"
            "5. Bearer token em .env\n"
            "6. pytest + curl /health\n"
            "7. N/A"
        )
        parsed = parse_numbered_answers(reply)
        self.assertEqual(len(parsed), 7)
        self.assertEqual(parsed["always_on"], "N/A")

    def test_outbox_idempotent_flush_and_scaffold(self) -> None:
        legacy = self.root / "legacy-tool"
        legacy.mkdir()
        (legacy / "README.md").write_text("# Legacy Tool\n\nFaz backup local.", encoding="utf-8")

        before = audit_repo(legacy)
        self.assertIn("missing_spec", before.issues)
        self.assertIn("unsafe_gitignore", before.issues)

        changed = scaffold_repo(legacy, approve=False)
        self.assertTrue(changed["gitignore"])
        self.assertTrue(changed["spec"])
        self.assertTrue(changed["tasks"])

        with connect(self.db_path) as conn:
            enqueue_outbox(conn, "1008088231", "Teste SDD", idempotency_key="k1")
            enqueue_outbox(conn, "1008088231", "Teste SDD", idempotency_key="k1")
            stats = flush_outbox(conn, self.env_path, sender=lambda t, c, m: (True, "ok"))
            self.assertEqual(stats["queued"], 1)
            self.assertEqual(stats["sent"], 1)

    def test_gobot_delivery_marks_questionnaire_outbox_sent(self) -> None:
        with patch("sdd_gate.cli._trigger_gobot_sdd", return_value=True):
            rc = main([
                "--db", str(self.db_path),
                "--env-file", str(self.env_path),
                "start", "--name", "demo-app", "--repo", str(self.repo), "--kind", "agent",
            ])
        self.assertEqual(rc, 0)

        with connect(self.db_path) as conn:
            row = conn.execute(
                "SELECT status, attempts, sent_at FROM outbox_messages ORDER BY id DESC LIMIT 1"
            ).fetchone()

        self.assertEqual(row["status"], "sent")
        self.assertEqual(row["attempts"], 1)
        self.assertTrue(row["sent_at"])


if __name__ == "__main__":
    unittest.main()
