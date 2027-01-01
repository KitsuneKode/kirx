"""What kirX hides in a command before it stores it, and what that means for starting the command again (pure: no kitty imports; unit-tested).

Only two things are hidden: the value of an option or name that is exactly a secret (`--api-key X`, `OPENAI_API_KEY=X`, `"apiKey": "X"`), and text in a known credential
format. Everything else is kept as it is: a guess like "forty letters in a row" also matches ordinary folders, and a stored command that lost a folder or a limit cannot be
started again. The program and its script are never touched.

Output that may be pasted (`sessions list --json`) hides more, because nothing is lost by it: `kittymux_journal.redact_argv`.
"""

from __future__ import annotations

import os
import re

HIDDEN = "<redacted>"

# The published prefixes, each with the length real ones have, so a folder called `sk-learn-experiments` is not one.
FORMATS = re.compile(r"(?<![A-Za-z0-9])(?:"
                     r"sk-(?:ant|proj|svcacct|admin|or-v1)-[\w-]{16,}|sk-[A-Za-z0-9]{20,}|(?:sk|pk|rk)_(?:live|test)_[A-Za-z0-9]{16,}|sbp_[A-Za-z0-9]{20,}"
                     r"|gh[pousr]_[A-Za-z0-9]{20,}|github_pat_\w{20,}|glpat-[\w-]{20,}|xox[abeprs]-[A-Za-z0-9-]{10,}|(?:AKIA|ASIA)[0-9A-Z]{16}"
                     r"|AIza[\w-]{30,}|ya29\.[\w-]{20,}|npm_[A-Za-z0-9]{30,}|hf_[A-Za-z0-9]{30,}|xai-[A-Za-z0-9]{30,}|gsk_[A-Za-z0-9]{30,}"
                     r"|eyJ[\w-]{10,}\.[\w-]{10,}\.[\w-]*)")
_URL = re.compile(r"(https?://)[^/\s@]+@|(://)[^/\s:@]*:[^/\s@]+@")                # a login in an address; `ssh://git@host` holds no secret
_HEADER = re.compile(r"(?i)\b(?:authorization|x-api-key|api-key)\s*:\s*\S.*", re.S)
_NAMED = re.compile(r"""(?P<name>[A-Za-z_][\w.-]*)(?P<sep>["']\s*:\s*|["']?=)(?P<value>"[^"]*"|'[^']*'|[^\s,;&"'}]+)""")      # `"name": x` or `name=x`, not prose

_LAST = {"token", "password", "passwd", "passphrase", "secret", "apikey", "bearer", "authorization"}
_LAST_TWO = {"api-key", "secret-key", "access-key", "auth-key", "private-key", "encryption-key"}
_A_NUMBER = {"max", "min", "stop", "start", "eos", "bos", "pad", "end", "per", "special"}       # `--max-token 4000` counts tokens, it does not hold one
_RUNTIMES = {"node", "nodejs", "bun", "deno", "python", "python3", "uv", "npx", "bunx", "env"}

# Options whose loss changes nothing about what the agent may do or where it sends its words.
_HARMLESS = {"mcp-config"}


def secret_name(name: str) -> bool:
    """Is this the name of a secret, by its last word: `--api-key`, `GITHUB_TOKEN`, `apiKey`, `model_providers.x.auth_token`? `--max-thinking-tokens`, `--token-file`
    and `--bearer-token-env-var` are not."""
    words = re.sub(r"(?<=[a-z0-9])(?=[A-Z])", "-", name.rpartition(".")[2]).lower().replace("_", "-").strip("-").split("-")
    if "-".join(words[-2:]) in _LAST_TWO:
        return True
    return words[-1] in _LAST and not (len(words) > 1 and words[-2] in _A_NUMBER)


def text(value: str) -> str:
    """`value` with every secret in it replaced."""
    def named(m):
        return m.group("name") + m.group("sep") + HIDDEN if secret_name(m.group("name")) else m.group(0)

    value = _URL.sub(lambda m: (m.group(1) or m.group(2)) + HIDDEN + "@", value) if "://" in value and "@" in value else value
    if ":" in value or "=" in value:
        value = _NAMED.sub(named, _HEADER.sub(lambda m: re.split(r"\s*:", m.group(0), maxsplit=1)[0] + ": " + HIDDEN, value))
    return FORMATS.sub(HIDDEN, value)


def program_words(argv: list) -> set:
    """The positions of the program and, behind a runtime, its script: what makes the command startable at all."""
    import kittymux_agents
    args, shift = kittymux_agents.command_argv(argv)
    keep = {0, shift}
    if args and os.path.basename(args[0]).lower() in _RUNTIMES and len(args) > 1 and not args[1].startswith("-") and not re.search(r"\s|=", args[1]):
        keep.add(shift + 1)
    return keep


def command(argv: list) -> list:
    """A command safe to store."""
    argv = [str(a) for a in argv]
    keep, out, hide = program_words(argv), [], False
    for i, tok in enumerate(argv):
        if i in keep:
            out.append(tok)
        elif hide and not tok.startswith("--"):
            out.append(HIDDEN)
        elif tok.startswith("-"):
            flag, eq, value = tok.partition("=")
            out.append(f"{flag}={HIDDEN if secret_name(flag) else text(value)}" if eq else text(tok))
        else:
            out.append(text(tok))
        hide = i not in keep and tok.startswith("-") and "=" not in tok and secret_name(tok)
    return out


def record(rec) -> bool:
    """Mask a stored record's command in place; True when that changed it. One that is not a list of words is masked as text."""
    argv = rec.get("argv") if isinstance(rec, dict) else None
    if isinstance(argv, list):
        safe = command(argv)
    elif isinstance(argv, str):
        safe = " ".join(command(["", *argv.split(" ")])[1:])
    else:
        return False
    rec["argv"] = safe
    return safe != argv


def startable(argv: list) -> tuple[list, list, str]:
    """(the command without what was hidden, what was left out, the option that stops it from being started, or ""). A hidden word is never run. A secret option goes
    with its value, and so does a first message. Any other option that held a secret may be a limit or an address, so the command is not started without it."""
    out, left_out, owner = [], [], ""
    for tok in argv:
        name = tok.partition("=")[0] if tok.startswith("-") else ""
        if name:
            owner = "" if "=" in tok else name
        if HIDDEN not in tok:
            out.append(tok)
            continue
        option = name or owner
        if option and not secret_name(option) and option.strip("-") not in _HARMLESS:
            return out, [*left_out, option], option
        if not name and owner and out and out[-1] == owner:
            out.pop()
        left_out.append(option or "a message with a secret in it")
        owner = "" if secret_name(option) else owner
    return out, left_out, ""
