"""A pane name matches one pane, or it matches none, or it names every pane it matched."""
import kmx_tmp  # noqa: F401  (temp dirs made here are removed at exit)
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "python"))

import kittymux_target as T  # noqa: E402


def row(pid, wid, title, kid="", kind="pane"):
    return {"window_id": wid, "title": title, "kid": kid, "kind": kind, "active": True}


def doc(*tabs, pid=9):
    return {"windows": [{"kitty_pid": pid, "tabs": list(tabs)}]}


class TargetTests(unittest.TestCase):
    def test_a_repeated_title_names_both_panes_and_changes_nothing(self):
        rows = T.members_of(doc(
            {"tab_id": 1, "title": "shell", "windows": [row(9, 1, "shell"), row(9, 2, "shell")]}))
        with self.assertRaises(T.Ambiguous) as caught:
            T.resolve(rows, "shell")
        self.assertEqual([r["id"] for r in caught.exception.candidates], ["kitty:9:1", "kitty:9:2"])

    def test_a_kid_picks_one_pane_when_the_titles_match(self):
        kid = "kid:" + "ab" * 8
        rows = T.members_of(doc(
            {"tab_id": 1, "title": "shell", "windows": [row(9, 1, "shell", kid), row(9, 2, "shell")]}))
        self.assertEqual(T.resolve(rows, kid)["window_id"], 1)

    def test_the_current_address_and_a_unique_window_number(self):
        rows = T.members_of({"windows": [
            {"kitty_pid": 9, "tabs": [{"tab_id": 1, "title": "a", "windows": [row(9, 4, "a")]}]},
            {"kitty_pid": 8, "tabs": [{"tab_id": 1, "title": "b", "windows": [row(8, 4, "b")]}]},
        ]})
        self.assertEqual(T.resolve(rows, "kitty:9:4")["pid"], 9)
        with self.assertRaises(T.Ambiguous):
            T.resolve(rows, "4")
        self.assertEqual(T.resolve(rows[:1], "4")["id"], "kitty:9:4")

    def test_a_dock_is_not_a_pane_and_a_dead_kitty_is_absent(self):
        rows = T.members_of(doc(
            {"tab_id": 1, "title": "chip", "windows": [row(9, 3, "chip", kind="dock"), row(9, 5, "work")]}),
            alive=lambda pid: pid == 9)
        self.assertEqual([r["title"] for r in rows], ["work"])
        hidden = T.members_of(doc(
            {"tab_id": 1, "title": "pal", "windows": [row(9, 7, "pal", kind="overlay"), row(9, 5, "work")]}))
        self.assertEqual([r["title"] for r in hidden], ["work"])
        gone = T.members_of(doc({"tab_id": 1, "title": "work", "windows": [row(9, 5, "work")]}), alive=lambda pid: False)
        self.assertEqual(gone, [])
        with self.assertRaises(T.Missing):
            T.resolve(rows, "chip")

    def test_an_existing_kid_is_kept_and_a_new_window_receives_one(self):
        class W:
            def __init__(self, current=""):
                self.user_vars = {"kittymux_id": current} if current else {}
                self.writes = 0

            def set_user_var(self, key, val):
                self.writes += 1
                self.user_vars[key] = val

        kept = W("kid:" + "cd" * 8)
        self.assertEqual(T.ensure_kid(kept), kept.user_vars["kittymux_id"])
        self.assertEqual(kept.writes, 0)
        fresh = W()
        made = T.ensure_kid(fresh)
        self.assertRegex(made, r"^kid:[0-9a-f]{16}$")
        self.assertEqual(fresh.writes, 1)

        class G:
            dock = object()

        class P:
            group = G()

        self.assertEqual(T.window_kind(P()), "dock")
        self.assertEqual(T.window_kind(object()), "pane")

        class Listed:
            """A live kitty window has no `.group`; the tab list names the group, and an overlay names its parent."""

            def __init__(self, group=None, parent=None):
                self._group = group
                self.overlay_parent = parent

            def tabref(self):
                return self

            @property
            def windows(self):
                return self

            def group_for_window(self, window):
                return self._group

        self.assertEqual(T.window_kind(Listed(group=G())), "dock")
        self.assertEqual(T.window_kind(Listed(group=object(), parent=object())), "overlay")
        self.assertEqual(T.window_kind(Listed(group=object())), "pane")

    def test_the_command_exits_3_and_names_both_when_the_title_is_shared(self):
        import importlib.machinery
        import importlib.util
        import json
        import tempfile
        from contextlib import redirect_stderr, redirect_stdout
        from io import StringIO
        path = os.path.join(os.path.dirname(__file__), "..", "bin", "kittymux")
        loader = importlib.machinery.SourceFileLoader("kittymux_cli_target", path)
        spec = importlib.util.spec_from_loader("kittymux_cli_target", loader)
        cli = importlib.util.module_from_spec(spec)
        loader.exec_module(cli)
        state = tempfile.mkdtemp()
        kid = "kid:" + "ef" * 8
        doc = {"version": 1, "windows": [{"kitty_pid": os.getpid(), "tabs": [{"tab_id": 1, "title": "shell", "windows": [
            {"window_id": 1, "title": "shell", "kind": "pane", "kid": kid, "active": True},
            {"window_id": 2, "title": "shell", "kind": "pane", "active": False},
        ]}]}]}
        with open(os.path.join(state, "tabs.json"), "w") as f:
            json.dump(doc, f)
        os.environ["KITTYMUX_STATE"] = state
        try:
            err, out = StringIO(), StringIO()
            with redirect_stderr(err), redirect_stdout(out):
                code = cli.target_cmd(["shell"])
            self.assertEqual(code, 3)
            text = err.getvalue()
            self.assertIn(kid, text)
            self.assertIn("kitty:%d:2" % os.getpid(), text)
            self.assertNotIn("focus", text)
            self.assertEqual(out.getvalue(), "")
            with redirect_stdout(out):
                code = cli.target_cmd([kid])
            self.assertEqual(code, 0)
            self.assertIn(kid, out.getvalue())
        finally:
            os.environ.pop("KITTYMUX_STATE", None)

    def test_superscript_digit_and_long_title_lookup(self):
        doc = {
            "windows": [{
                "kitty_pid": 100,
                "tabs": [{
                    "tab_id": 1,
                    "title": "t",
                    "members": [
                        {"window_id": 1, "kind": "pane", "title": "²"},
                        {"window_id": 2, "kind": "pane", "title": "a" * 80, "full_title": "a" * 81},
                    ],
                }],
            }]
        }
        rows = T.members_of(doc)
        self.assertEqual(T.resolve(rows, "²")["window_id"], 1)
        self.assertEqual(T.resolve(rows, "a" * 81)["window_id"], 2)


if __name__ == "__main__":
    unittest.main()
