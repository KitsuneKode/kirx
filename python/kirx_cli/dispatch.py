"""kirX — agent-aware workspaces inside kitty.

  kirx palette     start here (ctrl+alt+shift+space). Find tabs, agents, sessions, actions and Settings.

  kirx doctor      quick check; doctor --full runs all checks; doctor --bundle [DIR] writes generated, private support facts
  kirx demo        try kirX in an isolated window (your config is never touched)
  kirx hooks       print Claude Code hooks or select --codex or --devin for permission hooks. --install backs up and merges. --for KEY: the agent in one pane
  kirx layout      switch this kitty's bar on the fly:
                         layout mode [full|compact|hidden|cycle]   layout edge [left|right|bottom|top|cycle]
                         layout width [+N|-N|N]   layout preset NAME   layout pick   layout show
                         layout default [clear]   (pin the current layout as the start for new windows; otherwise new kitties start with your last choice)
  kirx inbox       everything that wants your attention (questions, permissions, usage limits, finished runs), newest first:
                         inbox [--all] [--json] [--limit N] [--waybar]   inbox ack [ID… | --all]   inbox clear   inbox jump [ID]   inbox watch   inbox ledger [--json]
  kirx sessions    save/restore sessions WITH the agents' conversations (claude --resume <id>, codex resume <id>, …) and make new ones from templates:
                         sessions [list] | save [NAME] [--all] [--direct] | restore [NAME|last] | autosave | new NAME [--template T] [--agent A] [--cwd DIR] | templates | check | prepare | rewrite FILE|--recent
                         sessions history [--since 7d] [--json]   sessions recover [NAME] [--since 6h]   (every agent session is journaled as it runs)
                         Restored agent windows ASK before resuming (Enter resume · n new · s shell · a all); KITTYMUX_RESUME=auto or `touch $STATE/resume-auto` skips the question
  kirx spawn       start agents straight into a new tab or split of the focused kitty (current directory), several at once:
                         spawn claude | spawn claude,codex,devin [--tab|--hsplit|--vsplit] [--cwd DIR]     (names or c x d u o a g)
  kirx actions     new NAME | list | check [NAME] [--switch] | try NAME [--json]   personal programs in ~/.config/kirx/actions
  kirx ask         "Question" [--timeout SECONDS]    pipe choices to kirx pick ["Title"] for the same card
  kirx pick        agent launcher for your window manager or shell: what needs you (longest-waiting first), every running agent, conversations you closed, a new agent — type, Enter, you are there:
                         pick [--menu rofi|fuzzel|fzf] [--list|--json]      (bind `kirx pick --menu rofi` in your window manager to reach any agent from anywhere)
  kirx pin         keep a conversation at the top of `pick` and out of the age limits; also unpin | settle | unsettle (settled ones fold away; `pick --all` shows them):
                         pin [KEY | --window ID]      (alt+p / alt+s in the picker do the same on the selected row)
  kirx fanout      ONE task to several agents at once, each in its own git worktree + branch + tab (they cannot collide), then compare what each did:
                         fanout "the task" claude,codex,devin [--name N] [--base REF]   (fanout - … < task.txt for anything secret)   fanout list | compare NAME | clean NAME [--yes] [--force]
  kirx changes     what the agent in a window changed since its run started: `7 files +142 −30` + the biggest files (never writes into your repo):
                         changes [--window ID] [--files] [--diff] [--json] [--all]     (also shown on a finished tab and in `pick`)
  kirx continue    see what would go to another computer with a project, and what stays (secrets, ignored files): continue --dry-run [--all] [DIR]   (nothing is sent)
  kirx app         drive a terminal app in a private Rex server (app --help)
  kirx rex         optional persistence: attach to a running Rex terminal, manage port forwards, or drop/upload local files into a remote terminal:
                         rex status [--json] | rex setup [--start] | rex rename LABEL | rex zoom | rex sync-theme
                         rex workspace [SESSION] [--new] | rex mode [on|off] | rex restore [--all] | rex running [--json]
                         rex new-tab | rex split | rex run -- CMD | rex detach | rex close | rex undo-close
                         rex attach SESSION_OR_BLOCK [-S SERVER] | rex open SESSION_OR_BLOCK [--split|--tab] [-S SERVER]
                         rex forward [ls [--json] | new SPEC [--session NAME]] [-S SERVER] | rex drop TARGET FILE… [-S SERVER]
  kirx phone       use your Rex-backed tabs from the Rex app on an iPhone or iPad: phone (shows a QR code) | phone list | phone remove ID
  kirx reopen      bring back the most recently closed agent conversation in a new tab (it asks before resuming)
  kirx notify      quiet the popups and bells (everything still lands in the inbox): notify status | mute [1h] | unmute | off | on | done off|on
  kirx snooze      no popups for ONE agent window for a while: snooze [1h] [--window ID] [--clear]
  kirx mute        mute ONE agent until you unmute it (listed with a bell-slash, never "needs you"): mute [TAB] | mute --list | unmute [TAB]
  kirx explain     why each agent pane is in its state, and every recent decision (state changes, notifications sent or held back):
                         explain [--window ID] [--last N] [--all] [--json]
  kirx settings    every on/off setting in one list (bar, notifications, safety, opt-in), what each does and why it is on or off:
                         settings [list] | on NAME [--yes] | off NAME | toggle NAME [--yes] | set NAME CHOICE | reset NAME|GROUP|all | apply | open     (open: the palette's Settings page)
  kirx skill       install or print the kirX agent skill for Claude Code, Codex, and OpenCode: skill [app] setup|status|remove|show [--agent NAME] [--project [DIR]] [--dry-run] [--json]
  kirx grant       grant [TARGET] | --list   let the agent in a pane start commands and control the panes it opens (asks first)
  kirx revoke      revoke [TARGET] | --all   take that back at once, leaving its programs running
  kirx open        open [--target TARGET] [--tab|--split] [--json] -- COMMAND [ARGS...]
  kirx read        read TARGET [--json] (redacted visible screen)
  kirx send        send TARGET TEXT [--enter] [--json] (plain programs only)
  kirx wait        wait TARGET (--exit|--state STATE...) [--timeout SECONDS] [--json]
  kirx close       close TARGET [--json]
  kirx events      state changes and inbox events as they happen, one JSON object per line: events [--after CURSOR] [--pane KEY] [--once] [--timeout SECONDS]
  kirx tabs        list every live tab across running kitties from tabs.json (safe for agents and scripts): tabs [--json]
  kirx target      name one pane (kid:…, kitty:<pid>:<window>, a window number, or a title). Two matches exit 3 and name both.
  kirx activity    every agent in every kitty, what needs you first (--json: data with memory and CPU, add --all-panes for all pane readings). `kirx panel` opens the same page
  kirx usage       how much of each plan is used and when it resets: usage [--window | --print]
  kirx peek        what you can do with one tab (a right-click on it): peek TAB_ID;  without an id: the activity page
  kirx focus back|forward|reopen   back / forward through the panes you were in; reopen the pane you closed last
  kirx float       floating panes: float toggle (this pane over the kitty window; again: back in its tab) | new | minimize (all, or back) | show WINDOW_ID
  kirx left        programs still running after their pane was closed, because they were detached on purpose: left [list] | left end PID|all
  kirx undo        bring back the tab or pane you just closed, still running (the setting Undo close says for how long): undo [list | ID]
  kirx quick       drop-down quick terminal (`kitten quick-access-terminal`): quick [toggle] | set KEY VALUE | show [--json] | reset
  kirx theme       theme picker card and live colour switcher: theme | theme list [--dark|--light|--json] | theme set NAME | theme reset
  kirx setup       open a named Projects plan in a new tab: setup NAME | setup --save NAME
  kirx worktree    new BRANCH AGENT [BASE] | files [PATH…|--none] | list | put-away NAME [--yes] | restore NAME
  kirx board       project checklist in a split pane: board ideas [list | add TEXT | tick N | done N] [--json]
  kirx projects    find a project, return to a conversation or start a saved tab
  kirx find        Find text in this pane, tab or kitty (ctrl+shift+/)
  kirx goto        Go to Directory card (browse local or remote Rex folders, cd this pane): goto [--list [DIR] [--json] | --cd DIR | --tab DIR | --rex TARGET [PATH]]
  kirx join        move this tab's panes into another tab as splits: join [--to TAB_ID] [--side right|below|left|above|auto] [--pane]
  kirx answer      answer an agent without opening its pane: answer KEY (what it waits for) | allow|deny --request-id ID | text WORDS (in its prompt; you press Enter)
  kirx keys        chords your own kitty config and kirX both define (kirX's wins: it loads later): keys [conflicts]
  kirx headers     when panes have a header: headers [always|splits|never|cycle|show]
  kirx screenshot  PNG of this kitty window (kitty's own renderer): screenshot [--tab|--window] [FILE]
  kirx upgrade     download a release (--rollback restores the last one), or refresh a checkout after git pull
  kirx uninstall   show what install.sh added (dry run); --yes removes it, --purge also deletes the state dir
  kirx workflow    internal nav, newtab, scratch and session helpers used by the shell shims
  kirx version

Compatibility: `kittymux` is the same command. `kittymux features` opens the settings list.
`demo` is the 30-second tour: a scratch kitty with a sample session, fake agents in
different states, and the real key bindings. Close the window when you're done.
"""

import os
import sys

import kittymux_cliargs
import kittymux_retired

from . import VERSION


def main(argv: list[str]) -> int:
    """Run a command. A usage error raised anywhere below (an option with no value) is exit 2 with its own words, and nothing has been started."""
    if "REX_BLOCK" in os.environ:
        import kittymux_kept
        kittymux_kept.refresh(os.environ)
    try:
        return _dispatch(argv)
    except kittymux_cliargs.UsageError as e:
        print(f"kirx {argv[0] if argv else ''}: {e}", file=sys.stderr)
        return 2


def _dispatch(argv: list[str]) -> int:
    cmd = argv[0] if argv else "help"
    if cmd == "--version":
        print(VERSION)
        return 0
    if cmd in ("version", "-V"):
        name = "kittymux" if os.path.basename(sys.argv[0]) == "kittymux" else "kirX"
        print(f"{name} {VERSION}")
        return 0
    if cmd == "app":
        from kirx_app.cli import main as app_cmd
        return app_cmd(argv[1:])
    if cmd == "uninstall":
        from .uninstall import uninstall
        return uninstall(argv[1:])
    if cmd == "workflow":
        from .workflow import workflow_cmd
        return workflow_cmd(argv[1:])
    if cmd == "doctor":
        from .doctor import doctor_cmd
        return doctor_cmd(argv[1:])
    if cmd == "upgrade":
        from .upgrade import upgrade
        return upgrade(argv[1:])
    if cmd == "demo":
        from .demo import demo
        return demo(argv[1:])
    if cmd == "hooks":
        from .hooks import hooks
        return hooks(argv[1:])
    if cmd == "layout":
        from .layout import layout
        return layout(argv[1:])
    if cmd == "panel":                                 # a key or a window-manager bind from before: what it showed is a page now
        cmd, argv = "activity", ["activity"]
    if cmd in kittymux_retired.COMMANDS:
        print(f"kirx {cmd} is gone: {kittymux_retired.COMMANDS[cmd]}")
        return 0
    if cmd == "headers":
        from .layout import headers_cmd
        return headers_cmd(argv[1:])
    if cmd == "explain":
        from .explain import explain
        return explain(argv[1:])
    if cmd == "inbox":
        from .inbox import inbox
        return inbox(argv[1:])
    if cmd == "sessions":
        from .sessions import sessions
        return sessions(argv[1:])
    if cmd == "resume-prompt":
        from .resume import resume_prompt
        return resume_prompt(argv[1:])
    if cmd == "spawn":
        from .spawn import spawn
        return spawn(argv[1:])
    if cmd == "actions":
        from .custom import actions
        return actions(argv[1:])
    if cmd == "ask" or cmd == "pick" and ("--timeout" in argv or (len(argv) == 1 or len(argv) == 2 and not argv[1].startswith("-")) and _choices_on_stdin()):
        from .questions import question
        return question(cmd, argv[1:])
    if cmd == "pick":
        from .pick import pick
        return pick(argv[1:])
    if cmd == "rex":
        from .rex import rex_cmd
        return rex_cmd(argv[1:])
    if cmd == "phone":
        from .phone import phone_cmd
        return phone_cmd(argv[1:])
    if cmd == "reopen":
        from .history import reopen
        return reopen(argv[1:])
    if cmd == "notify":
        from .notify import notify_cmd
        return notify_cmd(argv[1:])
    if cmd == "snooze":
        from .notify import snooze
        return snooze(argv[1:])
    if cmd in ("mute", "unmute"):
        from .notify import mute_cmd
        return mute_cmd(argv[1:], cmd == "mute")
    if cmd == "features":
        from .settings import features_cmd
        return features_cmd(argv[1:])
    if cmd == "settings":
        from .settings import settings_cmd
        return settings_cmd(argv[1:])
    if cmd in ("grant", "revoke", "open", "read", "send", "wait", "close"):
        import kittymux_panes
        from .sockets import _own_kitty_socket
        return kittymux_panes.command(cmd, argv[1:], _own_kitty_socket())
    if cmd == "events":
        from kittymux_events import command as events
        return events(argv[1:])
    if cmd == "skill":
        from .skill import skill_cmd
        return skill_cmd(argv[1:])
    if cmd == "tabs":
        from .tabs import tabs_cmd
        return tabs_cmd(argv[1:])
    if cmd == "target":
        from .target import target_cmd
        return target_cmd(argv[1:])
    if cmd == "keys":
        from .keys import keys_cmd
        return keys_cmd(argv[1:])
    if cmd == "join":
        from .panes import join_cmd
        return join_cmd(argv[1:])
    if cmd == "usage":
        from .usage import usage_cmd
        return usage_cmd(argv[1:])
    return _dispatch_actions(cmd, argv)


def _dispatch_actions(cmd: str, argv: list[str]) -> int:
    if cmd == "peek":
        from .modal import peek_cmd
        return peek_cmd(argv[1:])
    if cmd == "palette":
        from .modal import palette_cmd
        return palette_cmd(argv[1:])
    if cmd == "modal":
        from .modal import modal_cmd
        return modal_cmd(argv[1:])
    if cmd == "act":
        from .actions import act_cmd
        return act_cmd(argv[1:])
    if cmd == "focus":
        from .panes import focus_cmd
        return focus_cmd(argv[1:])
    if cmd == "float":
        from .panes import float_cmd
        return float_cmd(argv[1:])
    if cmd == "left":
        from .left import left_cmd
        return left_cmd(argv[1:])
    if cmd == "undo":
        from .undo import undo_cmd
        return undo_cmd(argv[1:])
    if cmd == "quick":
        from .quick import quick_cmd
        return quick_cmd(argv[1:])
    if cmd == "theme":
        from .theme import theme_cmd
        return theme_cmd(argv[1:])
    if cmd in ("setup", "worktree"):
        from .projects import project_cmd
        return project_cmd(argv)
    if cmd == "board":
        from kittymux_board import command
        return command(argv[1:])
    if cmd == "projects":
        if len(argv) == 1:
            from .modal import modal_cmd
            return modal_cmd(["projects"])
        if argv[1] in ("put-away", "restore"):
            from .projects import project_cmd
            return project_cmd(["worktree", *argv[1:]])
        print("usage: kirx projects [put-away NAME [--yes] | restore NAME]")
        return 0 if argv[1:] in (["--help"], ["-h"]) else 2
    if cmd == "find":
        from .modal import find_cmd
        return find_cmd(argv[1:])
    if cmd == "goto":
        from .goto import goto_cmd
        return goto_cmd(argv[1:])
    if cmd == "activity":
        from .pick import activity_cmd
        return activity_cmd(argv[1:])
    if cmd == "answer":
        from .answer import answer_cmd
        return answer_cmd(argv[1:])
    if cmd == "fanout":
        from .fanout import fanout
        return fanout(argv[1:])
    if cmd == "checkpoint":
        from .changes import checkpoint
        return checkpoint(argv[1:])
    if cmd == "changes":
        from .changes import changes_cmd
        return changes_cmd(argv[1:])
    if cmd == "continue":
        from .continue_on import continue_cmd
        return continue_cmd(argv[1:])
    if cmd in ("pin", "unpin", "settle", "unsettle"):
        from .history import lifecycle_verb
        return lifecycle_verb(cmd, argv[1:])
    if cmd == "screenshot":
        from .panes import screenshot
        return screenshot(argv[1:])
    print(__doc__)
    return 0 if cmd in ("help", "-h", "--help") else 2


def _choices_on_stdin():
    # Window-manager launchers commonly inherit /dev/null. Node gives a child a socket, not a pipe.
    import stat
    try:
        mode = os.fstat(sys.stdin.fileno()).st_mode
        return stat.S_ISFIFO(mode) or stat.S_ISREG(mode) or stat.S_ISSOCK(mode)
    except (OSError, AttributeError, ValueError):
        return False
