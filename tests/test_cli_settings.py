import kmx_tmp  # noqa: F401  (temp dirs made here are removed at exit)
import io
import json
import os
import shlex
import shutil
import subprocess
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from unittest import mock
from unittest.mock import patch

ROOT = os.path.join(os.path.dirname(__file__), "..")
sys.path.insert(0, os.path.join(ROOT, "python"))
from kirx_cli import dispatch, doctor, keys, panes, pick, settings, usage  # noqa: E402


TPL = """\
map ctrl+alt+u launch x
map ctrl+alt+shift+p kitten modal-kit.py projects
map ctrl+alt+comma launch y
map ctrl+alt+n new_os_window
map shift+left launch z
"""


class PainterTests(unittest.TestCase):
    """`kirx settings painter`, and the one line in `kirx doctor` that says what draws."""
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.dir.cleanup)
        env = patch.dict(os.environ, {"KITTYMUX_STATE": self.dir.name})
        env.start()
        self.addCleanup(env.stop)
        os.environ.pop("KITTYMUX_PAINTER", None)

    def run_settings(self, *argv):
        out = io.StringIO()
        with patch.object(settings, "_nudge_bars", return_value=0), patch.object(settings, "_reloaded", return_value=""), redirect_stdout(out):
            return settings.settings_cmd(list(argv)), out.getvalue()

    def test_the_setting_is_shown_changed_and_reset(self):
        saved = os.path.join(self.dir.name, "painter")
        self.assertRegex(self.run_settings("list")[1], r"painter +auto ")
        self.assertEqual(self.run_settings("painter", "rust")[0], 0)
        self.assertEqual(self.run_settings("painter"), (0, "rust\n"))
        self.assertEqual(self.run_settings("set", "painter", "cairo")[0], 0)
        self.assertEqual(self.run_settings("painter"), (0, "cairo\n"))
        self.assertEqual(self.run_settings("set", "painter", "auto")[0], 0)
        self.assertFalse(os.path.exists(saved))
        with mock.patch("sys.stderr", io.StringIO()):
            self.assertEqual(self.run_settings("painter", "crayons")[0], 2)
            self.assertEqual(self.run_settings("set", "painter", "crayons")[0], 2)
        self.assertEqual(self.run_settings("painter", "rust")[0], 0)
        self.assertTrue(os.path.exists(saved))
        for target in ("painter", "all"):
            settings.kittymux_switches.set_painter(self.dir.name, "cairo")
            self.assertEqual(self.run_settings("reset", target)[0], 0)
            self.assertFalse(os.path.exists(saved), target)
        self.assertIn("already the default", self.run_settings("reset", "painter")[1])

    def doctor_says(self, paint="", why="", wanted="auto", noise=""):
        answer = noise + json.dumps({"compat": True, "detail": "", "paint": paint, "why": why}) + "\n"
        settings.kittymux_switches.set_painter(self.dir.name, wanted)
        out, done = io.StringIO(), subprocess.CompletedProcess([], 0, answer, "")
        with patch.object(doctor.subprocess, "run", return_value=done), patch.object(doctor, "_kitty_version", return_value=(0, 51, 1)), redirect_stdout(out):
            doctor._check_requirements(doctor.Report())
        lines = [x for x in out.getvalue().splitlines() if "pictures" in x and ("✓" in x or "!" in x)]
        self.assertEqual(len(lines), 1, out.getvalue())
        return lines[0]

    def test_doctor_has_one_line_about_it(self):
        self.assertIn("pictures: kirX's painter", self.doctor_says("rust", "No module named 'cairo'"))
        self.assertIn("pictures: cairo", self.doctor_says("cairo", noise="noise\n"))
        self.assertIn("is from another version of kirX", self.doctor_says(why="No module named 'cairo'; x.so is from another version of kirX (1, not 2)"))
        self.assertIn("with Cairo, not with kirX's painter: x.so is not there", self.doctor_says("cairo", "x.so is not there", "rust"))
        with patch.object(doctor.json, "loads", side_effect=ValueError):
            self.assertIn("did not answer", self.doctor_says())


class UsedWrongly(unittest.TestCase):
    """Exit 2, with a word of help and never a traceback."""

    def run_cli(self, fn, argv):
        import contextlib
        out, err = io.StringIO(), io.StringIO()
        with tempfile.TemporaryDirectory() as d, patch.dict(os.environ, {"KITTYMUX_STATE": d}), redirect_stdout(out), contextlib.redirect_stderr(err):
            return fn(argv), err.getvalue()

    def test_next_needs_a_setting_with_choices(self):
        code, said = self.run_cli(settings.settings_cmd, ["next", "bell"])
        self.assertEqual((code, "on or off" in said), (2, True))
        with patch.object(settings, "_nudge_bars"), patch.object(settings, "_reloaded", return_value=""):
            self.assertEqual(self.run_cli(settings.settings_cmd, ["next", "closeguard"])[0], 0)

    def test_a_number_that_is_none(self):
        import kittymux_left
        from kirx_cli import left, undo
        rows = [{"pid": 7, "start": 1, "name": "vite", "id": 7}]
        with patch.object(kittymux_left, "load", return_value=rows), patch.object(undo, "_own_kitty_socket", return_value="unix:/x"), \
                patch.object(undo, "kept", return_value=rows):
            for word, code in (("\u00b2", 2), ("x", 2), ("-1", 2), ("9" * 5000, 1), ("8", 1)):
                with self.subTest(word=word[:9]):
                    self.assertEqual(self.run_cli(left.left_cmd, ["end", word])[0], code)
                    self.assertEqual(self.run_cli(undo.undo_cmd, [word])[0], code)


class ConflictTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.m = keys

    def test_exact_chord_conflicts(self):
        binds = [{"modmask": 12, "key": "U"}]                       # ctrl+alt+u
        self.assertEqual(self.m.conflicts_from_binds(binds, TPL), ["ctrl+alt+u"])

    def test_super_chord_is_not_a_conflict(self):
        binds = [{"modmask": 76, "key": "U"}, {"modmask": 77, "key": "P"}]   # super+ctrl+alt(+shift)
        self.assertEqual(self.m.conflicts_from_binds(binds, TPL), [])

    def test_numlock_bits_ignored(self):
        binds = [{"modmask": 12 | 16, "key": "n"}]
        self.assertEqual(self.m.conflicts_from_binds(binds, TPL), ["ctrl+alt+n"])

    def test_shift_distinguished(self):
        binds = [{"modmask": 12, "key": "P"}]                     # ctrl+alt+p, not +shift
        self.assertEqual(self.m.conflicts_from_binds(binds, TPL), [])
        binds = [{"modmask": 13, "key": "P"}]
        self.assertEqual(self.m.conflicts_from_binds(binds, TPL), ["ctrl+alt+shift+p"])

    def test_a_bind_inside_a_submap_is_not_a_conflict(self):
        # Hyprland's resize submap binds shift+left/right; they act only while that submap is entered, so they never take
        # kittymux's tab keys (doctor used to report them)
        binds = [{"modmask": 1, "key": "left", "submap": "resize"}, {"modmask": 12, "key": "e", "submap": ""}]
        self.assertEqual(self.m.conflicts_from_binds(binds, TPL + "\nmap shift+left x\nmap ctrl+alt+e y\n"), ["ctrl+alt+e"])

    def test_a_universal_bind_inside_a_submap_is_a_conflict(self):
        # a bind with the `u` flag acts in every submap; Hyprland reports the flag as the STRING "true"/"false"
        binds = [{"modmask": 1, "key": "left", "submap": "resize", "submap_universal": "true"},
                 {"modmask": 1, "key": "right", "submap": "resize", "submap_universal": "false"}]
        tpl = TPL + "\nmap shift+left x\nmap shift+right y\n"
        self.assertEqual(self.m.conflicts_from_binds(binds, tpl), ["shift+left"])
        binds[0]["submap_universal"] = True                   # a JSON boolean, should a later Hyprland send one
        self.assertEqual(self.m.conflicts_from_binds(binds, tpl), ["shift+left"])

    def test_a_taken_chord_names_the_twin_that_still_works(self):
        hints = self.m.twin_hints(["ctrl+alt+e", "ctrl+alt+shift+w", "ctrl+alt+z"])
        self.assertEqual(hints, ["ctrl+alt+e → ctrl+shift+f7 (kitty's own: number the panes)"])
        self.assertEqual(self.m.twin_hints([]), [])

    def test_named_keys(self):
        self.assertEqual(self.m.conflicts_from_binds([{"modmask": 12, "key": ","}], TPL), ["ctrl+alt+comma"])

    def test_template_avoids_the_keys_hyprland_takes_with_ctrl_alt(self):
        # What this user's Hyprland (HyDE, scrolling layout) binds on exactly ctrl+alt. The WM sees a global chord first, so a
        # kittymux map on one of these never fires (or fires twice). `kittymux doctor` checks the live binds; this pins the
        # template so a new key cannot be added on top of a known one (ctrl+alt+p once was: it is `layoutmsg promote`).
        reserved = "a s f c x p w m left right up down equal minus".split()
        tpl = open(os.path.join(ROOT, "kittymux-keys.conf.tpl"), encoding="utf-8").read()
        tpl = "\n".join(l for l in tpl.splitlines() if not l.startswith("map --when-focus-on"))   # tmux passthroughs
        binds = [{"modmask": 12, "key": k} for k in reserved]
        self.assertEqual(self.m.conflicts_from_binds(binds, tpl), [])

    def test_number_chords_are_panes_with_ctrl_alt_and_tabs_with_alt(self):
        """ctrl+alt+N focuses pane N (the digit ctrl+alt+e draws), alt+N jumps tabs; 0 is the LAST of each; no second chord for the same job."""
        tpl = open(os.path.join(ROOT, "kittymux-keys.conf.tpl"), encoding="utf-8").read()
        maps = {}
        for line in tpl.splitlines():
            parts = line.split(None, 2)
            if len(parts) == 3 and parts[0] == "map" and not parts[1].startswith("-"):
                maps[parts[1]] = parts[2].strip()
        for n in range(1, 10):
            self.assertEqual(maps[f"ctrl+alt+{n}"], f"nth_window {n - 1}")
            self.assertTrue(maps[f"alt+{n}"].endswith(f"mux-nav.sh {n}"), maps[f"alt+{n}"])
            self.assertNotIn(f"ctrl+alt+shift+{n}", maps)                      # the old alias is gone
        self.assertTrue(maps["alt+0"].endswith("mux-nav.sh last"))
        self.assertTrue(maps["ctrl+alt+0"].endswith("workflow pane last"))
        self.assertEqual(maps["ctrl+alt+e"], "focus_visible_window")

    def test_equalize_lives_with_the_resize_keys_and_resize_moves_the_edge_by_more_than_a_cell(self):
        tpl = open(os.path.join(ROOT, "kittymux-keys.conf.tpl"), encoding="utf-8").read()
        maps = {}
        for line in tpl.splitlines():
            parts = line.split(None, 2)
            if len(parts) == 3 and parts[0] == "map" and not parts[1].startswith("-"):
                maps[parts[1]] = parts[2].strip()
        self.assertEqual(maps["alt+shift+equal"], "layout_action equalize")
        self.assertNotIn("layout_action equalize", maps["ctrl+alt+0"])
        for key, word in (("h", "narrower"), ("l", "wider"), ("j", "taller"), ("k", "shorter")):
            action, kind, step = maps[f"alt+shift+{key}"].split()
            self.assertEqual((action, kind), ("resize_window", word))
            self.assertGreaterEqual(int(step), 2)

    def test_real_template_parses(self):
        tpl = open(os.path.join(ROOT, "kittymux-keys.conf.tpl"), encoding="utf-8").read()
        self.assertEqual(self.m.conflicts_from_binds([], tpl), [])


class FeaturesTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.m = settings

    def run_cmd(self, *argv, nudged=1, extra_env=None):
        import contextlib
        import io
        import tempfile
        sdir = tempfile.mkdtemp()
        env = {"KITTYMUX_STATE": sdir, **(extra_env or {})}
        out, err = io.StringIO(), io.StringIO()
        with mock.patch.dict(os.environ, env, clear=False), mock.patch.object(self.m, "_nudge_bars", return_value=nudged), \
                contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            for k in [k for k in os.environ if k.startswith("KITTYMUX_") and k not in env]:
                os.environ.pop(k)
            rc = self.m.features_cmd(list(argv))
        return rc, out.getvalue(), err.getvalue(), sdir

    def test_list_shows_every_feature_and_where_it_comes_from(self):
        rc, out, _err, _ = self.run_cmd()
        self.assertEqual(rc, 0)
        for name in ("folder", "panetitle", "titles", "pxbar"):
            self.assertIn(name, out)
        self.assertNotIn("KITTYMUX_", out)                     # nothing is held by the environment here

    def test_off_and_on_round_trip(self):
        rc, out, _e, sdir = self.run_cmd("off", "titles")
        self.assertEqual(rc, 0)
        self.assertTrue(os.path.exists(os.path.join(sdir, "titles-off")))

    def test_preset_and_unknown_names(self):
        rc, _o, _e, sdir = self.run_cmd("preset", "minimal")
        self.assertEqual(rc, 0)
        self.assertEqual(os.listdir(sdir), [])                 # one look: a preset's name from before puts it back, and says no more
        rc, _o, err, _ = self.run_cmd("on", "nonsense")
        self.assertEqual(rc, 2)
        self.assertIn("unknown setting", err)
        rc, _o, err, _ = self.run_cmd("preset", "loud")
        self.assertEqual(rc, 2)

    def test_usage_on_garbage(self):
        rc, _o, err, _ = self.run_cmd("frobnicate")
        self.assertEqual(rc, 2)
        self.assertIn("usage: kirx settings", err)

    def test_an_env_override_is_called_out(self):
        import contextlib
        import io
        import tempfile
        sdir = tempfile.mkdtemp()
        out = io.StringIO()
        with mock.patch.dict(os.environ, {"KITTYMUX_STATE": sdir, "KITTYMUX_TITLES": "off"}), mock.patch.object(self.m, "_nudge_bars"), \
                contextlib.redirect_stdout(out):
            self.m.features_cmd(["on", "titles"])
        self.assertIn("KITTYMUX_TITLES", out.getvalue())

    def test_help_prints_usage_and_succeeds(self):
        for flag in ("-h", "--help", "help"):
            rc, out, err, _ = self.run_cmd(flag)
            self.assertEqual(rc, 0, flag)
            self.assertIn("usage: kirx settings", out)
            self.assertEqual(err, "")

    def test_features_is_in_the_help_the_cli_prints(self):
        self.assertIn("kittymux features", dispatch.__doc__)

    def test_the_env_note_only_fires_for_a_value_that_actually_wins(self):
        _rc, out, _e, _ = self.run_cmd("on", "titles", extra_env={"KITTYMUX_TITLES": "banana"})
        self.assertNotIn("KITTYMUX_TITLES", out)                  # garbage is ignored by the resolver, so it does not "win"
        _rc, out, _e, _ = self.run_cmd("on", "titles", extra_env={"KITTYMUX_TITLES": "off"})
        self.assertIn("KITTYMUX_TITLES", out)

    def test_an_unwritable_state_dir_is_a_message_not_a_traceback(self):
        with mock.patch.object(self.m.kittymux_switches, "set_switch", side_effect=PermissionError("denied")):
            rc, out, err, _ = self.run_cmd("off", "titles")
        self.assertEqual(rc, 1)
        self.assertIn("denied", err)
        self.assertNotIn("Traceback", err)

    def test_it_says_how_many_kitties_it_reloaded(self):
        _rc, out, _e, _ = self.run_cmd("off", "titles", nudged=2)
        self.assertIn("reloaded 2 kitties", out)
        _rc, out, _e, _ = self.run_cmd("off", "titles", nudged=1)
        self.assertIn("reloaded 1 kitty", out)
        _rc, out, _e, _ = self.run_cmd("off", "titles", nudged=0)
        self.assertIn("no running kitty found", out)


class KeysCmdTests(unittest.TestCase):
    """`kittymux keys`: chords that BOTH your kitty config and kittymux define. kitty reads kittymux-keys.conf after your files and the last
    definition wins — a clash silently switches your own shortcut off."""

    @classmethod
    def setUpClass(cls):
        cls.m = keys

    def setUp(self):
        import tempfile
        self.tmp = tempfile.TemporaryDirectory()
        d = self.tmp.name
        with open(os.path.join(d, "kitty.conf"), "w") as f:
            f.write("include userprefs.conf\ninclude %s/kittymux-keys.conf\n" % d)
        with open(os.path.join(d, "userprefs.conf"), "w") as f:
            f.write("map ctrl+alt+shift+h launch --type=background /x/scratch-tab.sh --cwd /home/u/.config/hypr -- nvim\n"
                    "map ctrl+alt+q close_window_with_confirmation\n")
        with open(os.path.join(d, "kittymux-keys.conf"), "w") as f:
            f.write("map ctrl+alt+shift+h toggle_window_title_bars\nmap ctrl+alt+q close_window_with_confirmation\nmap ctrl+alt+z layout_action maximize\n")

    def tearDown(self):
        self.tmp.cleanup()

    def run_keys(self, *argv):
        import contextlib
        import io
        out, err = io.StringIO(), io.StringIO()
        with mock.patch.object(self.m, "CFG", self.tmp.name), contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            rc = self.m.keys_cmd(list(argv))
        return rc, out.getvalue(), err.getvalue()

    def test_it_lists_a_chord_both_define_with_different_actions_and_who_wins(self):
        rc, out, _e = self.run_keys()
        self.assertEqual(rc, 0)
        self.assertIn("ctrl+alt+shift+h", out)
        self.assertIn("userprefs.conf", out)
        self.assertIn("scratch-tab.sh", out)
        self.assertIn("toggle_window_title_bars", out)
        self.assertNotIn("ctrl+alt+q", out)                           # same action in both: not a clash
        self.assertIn("kirX", out.split("ctrl+alt+shift+h")[0])   # the header says kittymux's wins

    def test_it_says_so_when_nothing_clashes(self):
        with open(os.path.join(self.tmp.name, "userprefs.conf"), "w") as f:
            f.write("map ctrl+alt+x launch htop\n")
        rc, out, _e = self.run_keys("conflicts")
        self.assertEqual(rc, 0)
        self.assertIn("no chord is defined by both", out)

    def test_a_missing_kittymux_file_or_config_is_not_an_error(self):
        os.unlink(os.path.join(self.tmp.name, "kittymux-keys.conf"))
        rc, out, _e = self.run_keys()
        self.assertEqual(rc, 0)
        self.assertIn("no chord is defined by both", out)

    def test_junk_arguments_get_usage(self):
        rc, _o, err = self.run_keys("frobnicate")
        self.assertEqual(rc, 2)
        self.assertIn("usage: kirx keys", err)


class JoinCmdTests(unittest.TestCase):
    """`kittymux join`: the chord's twin for a shell. It only validates and hands over to python/join-kit.py in the kitty it was started inside."""

    @classmethod
    def setUpClass(cls):
        cls.m = panes

    def run_join(self, argv, sock="unix:/nonexistent/mykitty-1", win="7"):
        import io
        from contextlib import redirect_stderr
        from unittest.mock import patch
        err = io.StringIO()
        calls = []
        with patch.object(self.m, "_own_kitty_socket", return_value=sock), \
                patch.dict(os.environ, {"KITTY_WINDOW_ID": win} if win else {}, clear=False), \
                patch.object(self.m.subprocess, "run", side_effect=lambda cmd, **kw: calls.append(cmd) or type("R", (), {"returncode": 0})()), \
                redirect_stderr(err):
            if not win:
                os.environ.pop("KITTY_WINDOW_ID", None)
            rc = self.m.join_cmd(argv)
        return rc, err.getvalue(), calls

    def test_it_hands_over_to_the_kitten_in_this_kitty_for_this_pane(self):
        rc, _err, calls = self.run_join(["--to", "12", "--side", "below", "--pane"])
        self.assertEqual(rc, 0)
        cmd = calls[0]
        self.assertEqual(cmd[:6], ["kitty", "@", "--to", "unix:/nonexistent/mykitty-1", "kitten", "--match"])
        self.assertEqual(cmd[6], "id:7")
        self.assertTrue(cmd[7].endswith("python/join-kit.py"))
        self.assertEqual(cmd[8:], ["--to", "12", "--side", "below", "--pane"])

    def test_without_a_target_the_picker_opens(self):
        rc, _err, calls = self.run_join([])
        self.assertEqual(rc, 0)
        self.assertEqual(calls[0][8:], [])


class UsageLaunchTests(unittest.TestCase):
    def setUp(self):
        self.m = usage

    def test_picker_usage_entry_is_available_without_any_agents(self):
        with mock.patch.object(pick, "_focused_socket", return_value=None), mock.patch.object(pick, "_pick_data", return_value=([], [], [], [])), mock.patch.object(pick, "_focus_cwd", return_value=""), mock.patch("builtins.print") as out:
            self.assertEqual(pick.pick(["--json"]), 0)
            rows = json.loads(out.call_args.args[0])
        self.assertEqual(rows[0]["action"]["op"], "usage")

    def test_global_usage_opens_separate_window_and_clears_parent_identity(self):
        with mock.patch.dict(os.environ, KITTY_PID="7", KITTY_WINDOW_ID="8", KITTY_LISTEN_ON="unix:/synthetic", KITTYMUX_TARGET="unix:/synthetic"), mock.patch.object(self.m.subprocess, "Popen") as start:
            self.assertEqual(self.m.usage_cmd(["--window"]), 0)
        args, kw = start.call_args
        self.assertIn("kittymux-usage", args[0])
        self.assertTrue(kw["start_new_session"])
        self.assertNotIn("KITTY_PID", kw["env"])
        self.assertNotIn("KITTYMUX_TARGET", kw["env"])

    def test_inside_kitty_usage_uses_own_socket(self):
        with mock.patch.object(self.m, "_own_kitty_socket", return_value="unix:/own"), mock.patch.object(self.m, "_modal_launch", return_value=0) as launch, mock.patch.dict(os.environ, KITTY_WINDOW_ID="8"):
            self.assertEqual(self.m.usage_cmd([]), 0)
        launch.assert_called_once_with("unix:/own", "usage", 8)


class SettingsCmdTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.m = settings

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        env = {"KITTYMUX_STATE": self.tmp.name}
        for k in list(os.environ):
            if k.startswith("KITTYMUX_") and k != "KITTYMUX_STATE":
                env[k] = ""
        patcher = mock.patch.dict(os.environ, env)
        patcher.start()
        self.addCleanup(patcher.stop)
        nudge = mock.patch.object(self.m, "_nudge_bars", return_value=1)
        self.nudge = nudge.start()
        self.addCleanup(nudge.stop)

    def run_cmd(self, *argv):
        with mock.patch("sys.stdout") as out, mock.patch("sys.stderr") as err:
            code = self.m.settings_cmd(list(argv))
        join = lambda m: "".join(c.args[0] for c in m.write.call_args_list)       # noqa: E731
        return code, join(out), join(err)

    def files(self):
        return sorted(os.listdir(self.tmp.name))

    def test_list_shows_every_group_and_every_setting(self):
        code, out, _ = self.run_cmd()
        self.assertEqual(code, 0)
        import kittymux_switches as SW
        for group in SW.GROUPS:
            self.assertIn(group, out)
        for sw in SW.CATALOG:
            self.assertIn(sw.id, out)

    def test_off_and_on_write_and_remove_the_one_file(self):
        self.assertEqual(self.run_cmd("off", "bell")[0], 0)
        self.assertEqual(self.files(), ["bell-off"])
        self.assertEqual(self.run_cmd("on", "bell")[0], 0)
        self.assertEqual(self.files(), [])

    def test_a_risky_switch_needs_yes_and_says_why(self):
        for name in ("usage-live", "attention", "resume-auto"):
            code, _, err = self.run_cmd("on", name)
            self.assertEqual(code, 2, name)
            self.assertIn("--yes", err)
            self.assertEqual(self.files(), [], name)
        self.assertEqual(self.run_cmd("on", "usage-live", "--yes")[0], 0)
        self.assertEqual(self.files(), ["usage-live-on"])
        self.assertEqual(self.run_cmd("off", "usage-live")[0], 0)          # off never asks
        self.assertEqual(self.files(), [])

    def test_unknown_names_and_extra_words_are_usage_errors(self):
        self.assertEqual(self.run_cmd("on", "nope")[0], 2)
        self.assertEqual(self.run_cmd("off", "bell", "now")[0], 2)
        self.assertEqual(self.run_cmd("frobnicate")[0], 2)
        self.assertEqual(self.files(), [])

    def test_reset_by_name_by_group_and_all(self):
        for name in ("bell", "notify", "titles"):
            self.run_cmd("off", name)
        self.assertEqual(self.run_cmd("reset", "bell")[0], 0)
        self.assertEqual(self.files(), ["notify-off", "titles-off"])
        self.assertEqual(self.run_cmd("reset", "notifications")[0], 0)
        self.assertEqual(self.files(), ["titles-off"])
        self.assertEqual(self.run_cmd("reset", "all")[0], 0)
        self.assertEqual(self.files(), [])

    def test_a_setting_held_by_the_environment_says_so(self):
        with mock.patch.dict(os.environ, {"KITTYMUX_BELL": "0"}):
            code, out, _ = self.run_cmd("on", "bell")
        self.assertEqual(code, 0)
        self.assertIn("KITTYMUX_BELL", out)

    def test_apply_reloads_once_and_a_change_reloads_too(self):
        self.run_cmd("apply")
        self.assertEqual(self.nudge.call_count, 1)
        self.run_cmd("off", "titles")
        self.assertEqual(self.nudge.call_count, 2)

    def test_a_directory_in_the_way_is_exit_1_not_a_traceback(self):
        os.mkdir(os.path.join(self.tmp.name, "titles-off"))
        code, _, err = self.run_cmd("off", "titles")
        self.assertEqual(code, 1)
        self.assertIn("cannot save", err)


_GIT_ENV = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}     # never act on an inherited GIT_DIR (a hook running the suite)
_GIT_ENV.update(GIT_CONFIG_GLOBAL="/dev/null", GIT_CONFIG_SYSTEM="/dev/null", GIT_AUTHOR_NAME="t", GIT_AUTHOR_EMAIL="t@t",
                GIT_COMMITTER_NAME="t", GIT_COMMITTER_EMAIL="t@t")


@unittest.skipUnless(shutil.which("git"), "git not installed")
class LiveCheckoutTests(unittest.TestCase):
    """Live kitties load whatever the checkout they are linked to has checked out. A feature branch left checked out there ran
    as 'the release' for 10 days (2026-11-15..25) while main got fixes it never saw: doctor names the branch."""

    @classmethod
    def setUpClass(cls):
        cls.m = doctor

    def _git(self, repo, *args):
        subprocess.run(["git", "-C", repo, "-c", "commit.gpgsign=false", "-c", "core.hooksPath=/dev/null", *args],
                       check=True, capture_output=True, env=_GIT_ENV)

    def _root(self, name="root"):
        root = os.path.join(tempfile.mkdtemp(), name)
        os.makedirs(root)
        self.addCleanup(shutil.rmtree, os.path.dirname(root), True)
        return root

    def _install(self, root=None, git=True):
        root = root or self._root()
        repo, cfg = os.path.join(root, "repo"), os.path.join(root, "cfg")
        os.makedirs(os.path.join(repo, "python")); os.makedirs(cfg)
        with open(os.path.join(repo, "python", "tab_bar.py"), "w") as f:
            f.write("# bar\n")
        if git:
            self._git(repo, "init", "-q", "-b", "main")
            self._git(repo, "add", "-A"); self._git(repo, "commit", "-q", "-m", "init")
        os.symlink(os.path.join(repo, "python", "tab_bar.py"), os.path.join(cfg, "tab_bar.py"))
        return repo, cfg

    def _doctor(self, cfg):
        r = self.m.Report()
        out = io.StringIO()
        with redirect_stdout(out), patch.dict(os.environ, {"GIT_DIR": "/nonexistent-git-dir"}):   # the doctor must ignore it too
            self.m._doctor_live_checkout(r, cfg)
        return r.warn, out.getvalue()

    def test_main_checked_out_is_fine(self):
        repo, cfg = self._install()
        self.assertEqual(self.m.live_checkout(cfg), os.path.realpath(repo))
        warn, out = self._doctor(cfg)
        self.assertEqual(warn, 0)
        self.assertIn("on main", out)

    def test_a_feature_branch_checked_out_is_named(self):
        repo, cfg = self._install()
        self._git(repo, "switch", "-q", "-c", "feat/calm-otter")
        warn, out = self._doctor(cfg)
        self.assertEqual(warn, 1)
        self.assertIn("feat/calm-otter", out)
        self.assertIn("switch main", out)

    def test_a_detached_head_is_named(self):
        repo, cfg = self._install()
        self._git(repo, "switch", "-q", "--detach")
        warn, out = self._doctor(cfg)
        self.assertEqual(warn, 1)
        self.assertIn("detached", out)

    def test_uncommitted_edits_are_live_too(self):
        repo, cfg = self._install()
        with open(os.path.join(repo, "python", "tab_bar.py"), "a") as f:
            f.write("# half-edited\n")
        warn, out = self._doctor(cfg)
        self.assertEqual(warn, 1)
        self.assertIn("uncommitted", out)

    def test_a_tag_named_main_does_not_rename_the_branch(self):
        repo, cfg = self._install()
        self._git(repo, "tag", "main")
        self.assertEqual(self._doctor(cfg)[0], 0)

    def test_a_linked_worktree_is_told_to_upgrade_from_the_main_checkout(self):
        repo, cfg = self._install()
        wt = os.path.join(os.path.dirname(repo), "wt")
        self._git(repo, "worktree", "add", "-q", "-b", "feat/calm-otter", wt)
        os.unlink(os.path.join(cfg, "tab_bar.py"))
        os.symlink(os.path.join(wt, "python", "tab_bar.py"), os.path.join(cfg, "tab_bar.py"))
        warn, out = self._doctor(cfg)
        self.assertEqual(warn, 1)
        self.assertIn("worktree", out)
        self.assertIn(os.path.realpath(repo), out)                  # where to run `kittymux upgrade` from
        self.assertNotIn("switch main", out)                         # git refuses: main is checked out in the main checkout

    def test_a_path_with_a_space_is_quoted_in_the_hint(self):
        repo, cfg = self._install(self._root("my kitty"))
        self._git(repo, "switch", "-q", "-c", "feat/calm-otter")
        self.assertIn(shlex.quote(os.path.realpath(repo)), self._doctor(cfg)[1])

    def test_a_copy_inside_some_other_repository_says_nothing(self):
        root = self._root()
        self._git(root, "init", "-q", "-b", "master")                 # e.g. a dotfiles repository holding a plain copy
        repo, cfg = self._install(root, git=False)
        self.assertEqual(self._doctor(cfg), (0, ""))

    def test_a_failed_status_is_not_reported_as_clean(self):
        repo, cfg = self._install()
        real = self.m._git_live

        def flaky(r, *args):
            return (1, "") if args[:1] == ("status",) else real(r, *args)
        with patch.object(self.m, "_git_live", side_effect=flaky):
            warn, out = self._doctor(cfg)
        self.assertNotIn("on main", out)

    def test_not_a_git_checkout_says_nothing(self):
        repo, cfg = self._install(git=False)
        self.assertEqual(self._doctor(cfg), (0, ""))

    def test_no_linked_bar_says_nothing(self):
        root = tempfile.mkdtemp(); self.addCleanup(shutil.rmtree, root, True)
        self.assertIsNone(self.m.live_checkout(root))
        self.assertEqual(self._doctor(root), (0, ""))
