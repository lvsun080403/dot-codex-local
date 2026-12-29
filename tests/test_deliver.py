"""Offline tests. They never touch a real Codex profile or run an installed CLI."""
import contextlib
import importlib.util
import io
import json
import os
from pathlib import Path
import sqlite3
import sys
import tempfile
import unittest
from unittest import mock

SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "deliver.py"
spec = importlib.util.spec_from_file_location("dot_codex_deliver", SCRIPT)
deliver = importlib.util.module_from_spec(spec)
spec.loader.exec_module(deliver)

TID = "11111111-2222-4333-8444-555555555555"
QID = "aaaaaaaa-bbbb-4ccc-8ddd-eeeeeeeeeeee"
T0 = "2099-01-01T00:00:00.000Z"


def row(kind, payload, stamp=T0):
    return {"timestamp": stamp, "type": kind, "payload": payload}


class DeliverTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        root = Path(self.tmp.name)
        self.home = root / ".codex"
        (self.home / "sessions/2030/01/02").mkdir(parents=True)
        db = sqlite3.connect(self.home / "queue_1.sqlite")
        db.execute("create table queued_items (thread_id text, id text)")
        db.commit()
        db.close()
        self.receipts = root / "receipts"
        deliver.HOME = self.home
        deliver.RECEIPTS = self.receipts
        self.env = mock.patch.dict(os.environ, {"DOT_CODEX_CLI": sys.executable}, clear=False)
        self.env.start()
        self.addCleanup(self.env.stop)
        self.addCleanup(self.tmp.cleanup)
        self.rollout = self.write_index_and_rollout("Example thread title")

    def write_index_and_rollout(self, title, tid=TID, source=None):
        index = self.home / "session_index.jsonl"
        previous = index.read_text(encoding="utf8") if index.exists() else ""
        index.write_text(previous + json.dumps({"id": tid, "thread_name": title}) + "\n", encoding="utf8")
        rollout = self.home / f"sessions/2030/01/02/rollout-2030-01-02T00-00-00-{tid}.jsonl"
        meta = row("session_meta", {"id": tid, "source": source or "vscode"})
        rollout.write_text(json.dumps(meta) + "\n", encoding="utf8")
        return rollout

    def append(self, *events, rollout=None):
        with (rollout or self.rollout).open("a", encoding="utf8") as stream:
            for event in events:
                stream.write(json.dumps(event, ensure_ascii=False) + "\n")

    @staticmethod
    def user_event(text, stamp="2099-01-01T00:00:01.000Z"):
        return row("response_item", {"type": "message", "role": "user", "content": [{"type": "input_text", "text": text}]}, stamp)

    @staticmethod
    def answer_event(text, stamp="2099-01-01T00:00:02.000Z", phase="final_answer"):
        return row("response_item", {"type": "message", "role": "assistant", "phase": phase,
                                     "content": [{"type": "output_text", "text": text}]}, stamp)

    def queued_run(self, *args, **kwargs):
        self.command = args[0]
        db = sqlite3.connect(self.home / "queue_1.sqlite")
        with db:
            db.execute("insert into queued_items values (?, ?)", (TID, QID))
        db.close()
        result = mock.Mock(returncode=0, stdout=f"Queued message {QID} for thread {TID}.\n", stderr="")
        return result

    def test_find_by_uuid_and_exact_title_but_not_partial(self):
        meta, path = deliver.locate(TID)
        self.assertEqual(meta, {"thread": TID, "title": "Example thread title", "profile": "primary"})
        self.assertEqual(path, self.rollout)
        self.assertEqual(deliver.locate("Example thread title", by_name=True)[0]["thread"], TID)
        with self.assertRaisesRegex(ValueError, "exact local thread UUID"):
            deliver.locate("Example")
        with self.assertRaises(ValueError):
            deliver.locate("Example thread title")  # titles require the explicit find path

    def test_subagent_rollout_is_refused(self):
        other = "99999999-2222-4333-8444-555555555555"
        self.write_index_and_rollout("child", tid=other, source={"subagent": "parent"})
        with self.assertRaisesRegex(ValueError, "identity or type"):
            deliver.locate(other)

    def test_digest_normalises_only_crlf_and_outer_whitespace(self):
        self.assertEqual(deliver.digest(TID, "  a\r\nb\n"), deliver.digest(TID, "a\nb"))
        self.assertNotEqual(deliver.digest(TID, "a\nb"), deliver.digest(TID, "a\nB"))
        self.assertNotEqual(deliver.digest(TID, "a b"), deliver.digest(TID, "a  b"))

    def test_send_tracks_queued_received_replied_and_optional_reply(self):
        text = "Prepare the summary; do not deploy."
        with mock.patch.object(deliver.subprocess, "run", side_effect=self.queued_run):
            sent = deliver.submit(self.rollout, TID, text)
        self.assertEqual(sent["status"], "queued")
        self.assertEqual(sent["queue_id"], QID)
        self.assertIn(f"--message={text}", self.command)
        self.assertEqual(self.command[self.command.index("--thread") + 1], TID)
        token = sent["receipt"]
        self.append(self.user_event(text))
        state = deliver.status(self.rollout, TID, token)
        self.assertEqual((state["status"], state["received_at"]), ("received", "2099-01-01T00:00:01.000Z"))
        self.append(self.answer_event("interim", phase="commentary"))
        self.assertEqual(deliver.status(self.rollout, TID, token)["status"], "received")
        self.append(self.answer_event("Final result"))
        self.assertNotIn("reply", deliver.status(self.rollout, TID, token))
        final = deliver.status(self.rollout, TID, token, reply=True)
        self.assertEqual((final["status"], final["reply"]), ("replied", "Final result"))
        self.assertNotIn("reply", deliver.status(self.rollout, TID, token))

    def test_second_send_is_duplicate_without_second_cli_call(self):
        text = "one delivery only"
        with mock.patch.object(deliver.subprocess, "run", side_effect=self.queued_run) as run:
            first = deliver.submit(self.rollout, TID, text)
            second = deliver.submit(self.rollout, TID, text)
        self.assertEqual(run.call_count, 1)
        self.assertTrue(second["duplicate"])
        self.assertEqual(first["receipt"], second["receipt"])
        self.assertEqual(second["status"], "queued")

    def test_recent_identical_user_row_prevents_resend_without_receipt(self):
        text = "already visible"
        self.append(self.user_event(text, stamp=deliver.stamp(__import__("time").time() + 60)))
        with mock.patch.object(deliver.subprocess, "run") as run:
            result = deliver.submit(self.rollout, TID, text)
        run.assert_not_called()
        self.assertEqual((result["status"], result["duplicate"]), ("received", True))

    def test_repeat_requires_confirmed_previous_and_new_stable_key(self):
        text = "send this again"
        with mock.patch.object(deliver.subprocess, "run", side_effect=self.queued_run) as run:
            first = deliver.submit(self.rollout, TID, text)
            with self.assertRaisesRegex(ValueError, "unresolved"):
                deliver.submit(self.rollout, TID, text, "request-0001")
            with self.assertRaisesRegex(ValueError, "stable, unique"):
                deliver.submit(self.rollout, TID, text, "short")
            self.append(self.user_event(text), self.answer_event("done"))
            repeat = deliver.submit(self.rollout, TID, text, "request-0001")
            again = deliver.submit(self.rollout, TID, text, "request-0001")
        self.assertEqual(run.call_count, 2)
        self.assertNotEqual(first["receipt"], repeat["receipt"])
        self.assertEqual(repeat["status"], "queued")
        self.assertTrue(again["duplicate"])
        self.assertEqual(again["receipt"], repeat["receipt"])
        self.assertIn("content_hash", json.loads((self.receipts / TID / f"{repeat['receipt']}.json").read_text(encoding="utf8")))

    def test_queue_disappearance_is_unconfirmed_not_resend(self):
        db = sqlite3.connect(self.home / "queue_1.sqlite")
        with mock.patch.object(deliver.subprocess, "run", side_effect=self.queued_run):
            sent = deliver.submit(self.rollout, TID, "waiting in queue")
        self.assertEqual(deliver.status(self.rollout, TID, sent["receipt"])["status"], "queued")
        # The read-only query never removes anything.
        self.assertEqual(db.execute("select count(*) from queued_items").fetchone()[0], 1)
        db.execute("delete from queued_items")
        db.commit()
        db.close()
        self.assertEqual(deliver.status(self.rollout, TID, sent["receipt"])["status"], "left_queue_unconfirmed")

    def test_unreadable_queue_is_unknown(self):
        with mock.patch.object(deliver.subprocess, "run", side_effect=self.queued_run):
            sent = deliver.submit(self.rollout, TID, "queue unavailable")
        db = sqlite3.connect(self.home / "queue_1.sqlite")
        db.execute("drop table queued_items")
        db.commit()
        db.close()
        (self.home / "queue_1.sqlite").write_bytes(b"not a sqlite database")
        self.assertEqual(deliver.status(self.rollout, TID, sent["receipt"])["status"], "queue_state_unknown")

    def test_cli_rejection_is_recorded_without_resend(self):
        failed = mock.Mock(returncode=1, stdout="", stderr="Access is denied. (os error 5)")
        with mock.patch.object(deliver.subprocess, "run", return_value=failed):
            result = deliver.submit(self.rollout, TID, "must not be confirmed")
        self.assertEqual(result["status"], "unknown")
        self.assertEqual(result["detail"], "access is denied")

    def test_timeout_is_safe_and_validation_rejects_bad_input(self):
        with mock.patch.object(deliver.subprocess, "run", side_effect=deliver.subprocess.TimeoutExpired("codex", 35)):
            timed_out = deliver.submit(self.rollout, TID, "slow queue call")
        self.assertEqual((timed_out["status"], timed_out["detail"]), ("unknown", "TimeoutExpired"))
        for bad in ("", "   ", "nul\0byte", "x" * 12001):
            with self.assertRaises(ValueError):
                deliver.submit(self.rollout, TID, bad)

    def test_profile_guard_and_receipt_validation(self):
        with self.assertRaisesRegex(ValueError, "invalid receipt"):
            deliver.receipt_path(TID, "../../outside")
        other = Path(self.tmp.name) / "elsewhere"
        with mock.patch.dict(os.environ, {"CODEX_HOME": str(other)}):
            with self.assertRaisesRegex(ValueError, "cross-profile"):
                deliver.verify_host()
        deliver.verify_host()

    def test_find_output_hides_raw_log_and_cli_reports_name(self):
        self.append(self.user_event("latest request"))
        with mock.patch.object(sys, "argv", [str(SCRIPT), "find", TID]):
            result = deliver.main()
        self.assertEqual(result["profile"], "primary")
        # cli() resolves the override; on hosted Unix runtimes sys.executable is often a symlink.
        self.assertEqual(result["cli"], Path(sys.executable).resolve().name)
        self.assertEqual(result["latest_user"], "2099-01-01T00:00:01.000Z")
        self.assertNotIn("content", result)

    def test_cli_override_must_exist(self):
        deliver.CLI = None
        with mock.patch.dict(os.environ, {"DOT_CODEX_CLI": str(Path(self.tmp.name) / "missing.exe")}):
            with self.assertRaisesRegex(ValueError, "does not name a file"):
                deliver.cli()


if __name__ == "__main__":
    unittest.main()
