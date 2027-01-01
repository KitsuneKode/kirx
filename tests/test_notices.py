import sys
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "python"))
import kittymux_inbox as inbox
import kittymux_scan as scan
import kittymux_psp as psp
import kittymux_state as state


class Notices(unittest.TestCase):
    def test_cancelled_or_child_completion_is_inbox_only(self):
        for msg in ("Task finished: cancelled", "Subagent finished", "Sub-agent done"):
            self.assertEqual(inbox.classify_text(msg)[0], "info")

    def test_explicit_idle_after_work_is_not_a_completion(self):
        entry = {}
        self.assertEqual(state.resolve(entry, "codex", "working", 100, False), "working")
        entry.update(status="idle", ts_status=103)
        self.assertEqual(state.resolve(entry, "codex", "", 110, False), "idle")

    def test_child_cannot_finish_a_running_root(self):
        records = [{"id": "", "state": "working"}, {"id": "task/1", "state": "done"}]
        w = Mock(id=123)
        w.program_status.as_list.return_value = records
        self.assertEqual(psp.read_native(w, 10)["state"], "working")

    def test_move_on_and_exit_release_only_that_pane(self):
        for agent in ("claude", None):
            notices = {"1": Mock(), "2": Mock()}
            with patch.dict(vars(scan._RT), notices=notices, book={}, verdicts={"1": {"state": "waiting", "agent": "claude"}}), \
                    patch.object(scan, "agent_of", return_value=agent), patch.object(scan, "_panes", return_value={}), \
                    patch.object(scan, "_screen_text", return_value="• Working (3s • esc to interrupt)"), \
                    patch.object(scan, "_settle_prompts"), patch.object(scan, "_journal_note"):
                one = notices["1"]
                scan.scan_window(Mock(id=1, is_focused=False, user_vars={}), 100)
                one.close.assert_called_once()
                notices["2"].close.assert_not_called()
