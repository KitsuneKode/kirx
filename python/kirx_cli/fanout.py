import json
import os
import shutil
import sys
import time

import kittymux_changes
import kittymux_cliargs
import kittymux_fanout
import kittymux_launcher
import kittymux_layout
import kittymux_switches

from . import HOME_DIR
from .common import BAD, OK, c
from .sockets import _focused_socket, _launch_tab_before_scratch, _no_socket


def _prompt_forms() -> dict:
    user = os.path.join(os.environ.get("XDG_CONFIG_HOME") or os.path.expanduser("~/.config"), "kittymux", "prompt.json")
    return kittymux_launcher.load_prompt_forms(os.path.join(HOME_DIR, "assets", "agent-prompt.json"), user)


def fanout(argv: list[str]) -> int:
    """`kirx fanout - claude,codex,devin [--name N] [--base REF] [--cwd DIR]` — the same task to several agents at once, each in its OWN git worktree and branch
    (`<repo>/.worktrees/<name>-<agent>`, from one base commit), one tab each, so they cannot step on each other. Then `fanout compare NAME` to see what each did.
    Also: `fanout list` · `fanout compare NAME` · `fanout clean NAME [--yes] [--force]`."""
    usage = "usage: kirx fanout - AGENT[,AGENT…] [--name N] [--base REF] [--cwd DIR]   |   fanout list | compare NAME | clean NAME [--yes] [--force]"
    opts, pos, it = {}, [], iter(argv)
    for a in it:
        if a in ("--name", "--base", "--cwd"):
            opts[a[2:]] = kittymux_cliargs.take(it, a)
        elif a in ("--yes", "--force"):
            opts[a[2:]] = True
        elif a.startswith("-") and a != "-":
            print(f"kirx fanout: unknown option {a}\n{usage}", file=sys.stderr)
            return 2
        else:
            pos.append(a)
    sdir = kittymux_layout.state_dir()
    records = kittymux_fanout.load(sdir)
    if pos[:1] == ["list"] and len(pos) == 1:
        for name, r in sorted(records.items(), key=lambda kv: -kv[1].get("created", 0)):
            print(f"  {name:<28} {', '.join(i['agent'] for i in r['agents']):<34} {time.strftime('%Y-%m-%d %H:%M', time.localtime(r.get('created', 0)))}  {kittymux_launcher.clean_text(r.get('prompt', ''), 50)}")
        if not records:
            print("no fan-outs yet")
        return 0
    if pos[:1] in (["compare"], ["clean"]) and len(pos) == 2 and pos[1] in records:
        rec = records[pos[1]]
        if pos[0] == "compare":
            rows = kittymux_fanout.compare(sdir, rec)
            print(c("1", f"{pos[1]}") + c("2", f"   base {rec['base'][:8]}   {kittymux_launcher.clean_text(rec.get('prompt', ''), 60)}"))
            for r in rows:
                text = "worktree gone" if not r["exists"] else kittymux_changes.format_summary(r["summary"]) if r["summary"] else "unreadable"
                print(f"  {r['agent']:<14} {text:<22} {c('2', r['branch'])}")
            return 0
        if not opts.get("yes"):
            print(c("2", "dry run — nothing is removed (add --yes)"))
            for it_ in rec["agents"]:
                print(f"  would remove worktree {it_['path']} and branch {it_['branch']}" + ("" if opts.get("force") else "   (kept if dirty or unmerged)"))
            return 0
        notes = kittymux_fanout.remove(rec["repo"], rec["agents"], force=bool(opts.get("force")), name=pos[1])
        for n in notes:
            print(f"  {n}")
        if any(n.startswith("kept") for n in notes):
            return 1
        kittymux_fanout.forget(sdir, pos[1])
        return 0
    if len(pos) != 2:
        print(usage, file=sys.stderr)
        return 2
    if pos[0] != "-":
        print("kirx fanout: read the task from stdin with kirx fanout - AGENTS < task.txt", file=sys.stderr)
        return 2
    agent_arg = pos[1]
    prompt = sys.stdin.read(kittymux_launcher.PROMPT_MAX + 2).removesuffix("\n")
    forms = _prompt_forms()
    agents, seen = [], set()
    for n in agent_arg.split(","):
        a = kittymux_launcher.resolve_agent(n)
        if not a:
            print(f"{BAD} kirx fanout: '{n}' is not a known agent ({', '.join(kittymux_launcher.SPAWN_ORDER)})", file=sys.stderr)
            return 2
        if a not in seen:
            seen.add(a)
            agents.append(a)
    for a in agents:
        if not shutil.which(a):
            print(f"{BAD} kirx fanout: {a} is not installed (not on PATH)", file=sys.stderr)
            return 1
        if a not in forms:
            print(f"{BAD} kirx fanout: no verified way to give {a} a first prompt (add it to ~/.config/kittymux/prompt.json)", file=sys.stderr)
            return 1
    if len(prompt) > kittymux_launcher.PROMPT_MAX or kittymux_launcher.validate_prompt(prompt) is None:
        print(f"{BAD} kirx fanout: the prompt must be 1–{kittymux_launcher.PROMPT_MAX} characters and not start with '-'", file=sys.stderr)
        return 2
    prompt = kittymux_launcher.validate_prompt(prompt)
    cwd = os.path.abspath(os.path.expanduser(opts.get("cwd") or os.getcwd()))
    repo = kittymux_fanout.main_repo(cwd)
    if repo is None:
        print(f"{BAD} kirx fanout: {cwd} is not inside a git repository (parallel agents need a worktree each)", file=sys.stderr)
        return 1
    name = opts.get("name") or time.strftime("fanout-%m%d-%H%M")
    if not kittymux_fanout.NAME_RE.match(name):
        print(f"{BAD} kirx fanout: --name is letters, digits, . _ - (up to 41)", file=sys.stderr)
        return 2
    base = kittymux_fanout.resolve_base(repo, opts.get("base"))
    if base is None:
        print(f"{BAD} kirx fanout: --base {kittymux_launcher.clean_text(opts.get('base') or 'HEAD', 60)} is not a commit in {repo}", file=sys.stderr)
        return 1
    sock = _focused_socket()
    if not sock:
        return _no_socket("fanout")
    items, err = kittymux_fanout.create(repo, name, base, agents, base_ref=opts.get("base") or "HEAD")
    if err:
        print(f"{BAD} kirx fanout: {err}", file=sys.stderr)
        return 1
    try:
        task = kittymux_fanout.save(sdir, name, repo, base, prompt, items)
    except OSError:
        print("kirx fanout: could not save the private task. The worktrees are still present.", file=sys.stderr)
        return 1
    instruction = "Read and carry out my task in the local file " + json.dumps(task)
    relay = os.path.join(HOME_DIR, "bin", "mux-pty") if kittymux_switches.enabled("relay", kittymux_layout.state_dir()) else None
    failed = 0
    for it_ in items:
        exe = shutil.which(it_["agent"])
        extra = kittymux_launcher.prompt_args(forms, it_["agent"], instruction)
        make = lambda scratch, it_=it_, exe=exe, extra=extra, relay=relay: kittymux_launcher.launch_args(      # noqa: E731
            it_["agent"], exe, "tab", it_["path"], None, scratch, extra, f"{it_['agent']} · {name}", relay=relay)
        if _launch_tab_before_scratch(sock, make):
            print(f"{OK} {it_['agent']:<14} {c('2', it_['branch'])}")
        else:
            failed += 1
            print(f"{BAD} kitty did not start {it_['agent']} (its worktree is ready: {it_['path']})", file=sys.stderr)
    print(c("2", f"  base {base[:8]} · see what each did: kirx fanout compare {name} · tidy up: kirx fanout clean {name} --yes"))
    return 1 if failed else 0
