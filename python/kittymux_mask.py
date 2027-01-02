"""What kirX hides in a command before it stores it, and what that means for starting the command again (pure: no kitty imports; unit-tested).

Only two things are hidden: the value of an option, name, header, cookie or query field that is exactly a secret (`--api-key X`, `OPENAI_API_KEY=X`, `"apiKey": "X"`), and
text in a known credential format. Everything else is kept as it is: a guess like "forty letters in a row" also matches ordinary folders, and a stored command that lost a folder or a limit cannot be
started again. The program and its script are never touched.

Output that may be pasted (`sessions list --json`) hides more, because nothing is lost by it: `kittymux_journal.redact_argv`.
"""

from __future__ import annotations

import json
import os
import re
import urllib.parse

HIDDEN = "<redacted>"

# The published prefixes, each with the length real ones have, so a folder called `sk-learn-experiments` is not one.
FORMATS = re.compile(r"(?<![A-Za-z0-9])(?:"
                     r"sk-(?:ant|proj|svcacct|admin|or-v1)-[\w-]{16,}|sk-[A-Za-z0-9]{20,}|(?:sk|pk|rk)_(?:live|test)_[A-Za-z0-9]{16,}|sbp_[A-Za-z0-9]{20,}"
                     r"|gh[pousr]_[A-Za-z0-9]{20,}|github_pat_\w{20,}|glpat-[\w-]{20,}|xox[abeprs]-[A-Za-z0-9-]{10,}|(?:AKIA|ASIA)[0-9A-Z]{16}"
                     r"|AIza[\w-]{30,}|ya29\.[\w-]{20,}|npm_[A-Za-z0-9]{30,}|hf_[A-Za-z0-9]{30,}|xai-[A-Za-z0-9]{30,}|gsk_[A-Za-z0-9]{30,}"
                     r"|eyJ[\w-]{10,}\.[\w-]{10,}\.[\w-]*)")
_PEM = re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----.*?(?:-----END [A-Z ]*-----|\Z)", re.S)
_LOGIN = re.compile(r"((?i:https?)://)[^/\s@]+@|(://)[^/\s:@]*:[^/\s@]+@")                # a login in an address; `ssh://git@host` holds no secret
_ADDRESS = re.compile(r"(?<![\w+.-])[A-Za-z][\w+.-]*://[^\s\"'<>\\]+")
_FIELD = re.compile(r"[?&#;]([^=&#;?]+)=")
_SIGNED = {"sig", "signature", "x-amz-signature", "x-goog-signature", "x-amz-credential", "x-goog-credential"}       # what makes a signed link work
# A value as shells, JSON and TOML write one: quoted (also one level down, `\"…\"`), pieces glued together, a quote that was cut off. Or one plain word.
_VALUE = r"""(?:(?P<{0}>\\+["']).*?(?:(?P={0})|\Z)|(?:"(?:\\.|[^"\\])*(?:"|\Z)|'[^']*(?:'|\Z)|\\.|[^\s;&|"'\\}}])+)"""
_GAP = r"(?:\s|\\\n)+"
_NAMED = re.compile(r"(?<![\w.-])(?P<name>-*[A-Za-z_][\w.-]*)(?P<sep>\\*[\"']\s*[:=]\s*|\s*=\s*)")      # `"name": x` or `name = x`, not prose
_OPTION = re.compile(r"""(?<![\w-])(?P<name>(?P<open>\\*["']|)--?[A-Za-z][\w-]*(?P=open))(?P<sep>""" + _GAP + ")")       # `--api-key x` inside a longer text
_ONE = re.compile(_VALUE.format("q"), re.S)
_QUOTED = re.compile(r"""(["']).*?(?<!\\)\1""", re.S)
# curl's options that can hold one: alone, behind others that take nothing (`-su x`), with the value attached (`-ux`), and each of them in quotes.
_CURL = re.compile(r"""(?<![\w-])(?P<open>\\*["']|)(?P<name>-[0-46#aBfgGiIjJklLMnNOpqRsSvVZ]*[ubHd]|--(?:user|cookie|header|data)(?![\w-]))(?P<sep>(?P=open)""" + _GAP + "|=|)")
_HEADER = re.compile(r"""(?P<quote>["']?)(?<![\w-])(?P<name>[A-Za-z][\w-]*)(?P<sep>\s*:\s*)(?=\S)""")
_BEARER = re.compile(r"(?i)\b(bearer\s+)(?=\S*\d)[\w.~+/=-]{12,}")

_LAST = {"token", "password", "passwd", "passphrase", "secret", "apikey", "bearer", "authorization", "cookie"}
_HEADERS = {"authorization", "proxy-authorization", "cookie", "set-cookie"}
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
    """`value` with every secret in it replaced. What can be read as JSON or as an address is read, and masked by its names; the rest by how names and values are written."""
    if value.lstrip()[:1] in ("{", "["):
        try:
            data = json.loads(value)
        except (ValueError, RecursionError):
            pass
        else:
            safe = _parsed(data)
            return value if safe == data else json.dumps(safe, ensure_ascii=False)
    value = _PEM.sub(HIDDEN, value)
    if "://" in value:
        value = _ADDRESS.sub(lambda m: _address(m.group(0)), _LOGIN.sub(lambda m: (m.group(1) or m.group(2)) + HIDDEN + "@", value))
    if ":" in value:
        value = _headers(value)
    if "=" in value or ":" in value:
        value = _values(_NAMED, value)
    if "-" in value:
        value = _values(_OPTION, _curl(value) if "curl" in value else value)
    return FORMATS.sub(HIDDEN, _BEARER.sub(lambda m: m.group(1) + HIDDEN, value))


def _parsed(data, name: str = ""):
    if isinstance(data, dict):
        return {k: _parsed(v, k) for k, v in data.items()}
    if isinstance(data, list):
        return [_parsed(v, name) for v in data]
    if name and _secret_header(name) and data not in (None, "", True, False):
        return HIDDEN
    return text(data) if isinstance(data, str) else data


def _address(url: str, deep: int = 0) -> str:
    """An address with the secrets of its query and fragment hidden, also those of an address inside one of its values."""
    at = 0
    while m := _FIELD.search(url, at):
        at, name = m.end(), urllib.parse.unquote(m.group(1))
        hide = secret_name(name) or name.lower() in _SIGNED
        value = re.compile("[^&#;]*" if hide else "[^&#;?]*").match(url, at).group()       # an address that is written out in it goes on behind the `?`, and is read next
        inner = urllib.parse.unquote(value)
        if not hide and inner != value:
            safe = inner if "=" not in inner else _address(inner, deep + 1) if deep < 4 else ""
            hide = safe != inner or text(inner) != inner
        if hide and value:
            url = url[:at] + HIDDEN + url[at + len(value):]
            at += len(HIDDEN)
    return url


def _headers(value: str) -> str:
    """`Name: value` as HTTP writes it, up to the end of the quotes it stands in, else to the end: a header's value has no end of its own."""
    at = 0
    while m := _HEADER.search(value, at):
        at = m.end()
        name = m.group("name").lower()
        if name in _HEADERS or "-" in name and secret_name(name):
            quote = m.group("quote")
            end = re.compile(r"(?<!\\)" + quote).search(value, m.end()) if quote else None
            value = value[:m.end("name")] + ": " + HIDDEN + (value[end.start():] if end else "")
    return value


def _secret_header(name: str) -> bool:
    return secret_name(name) or name.lower() in _HEADERS


def _values(names, value: str) -> str:
    """`value` with what stands behind every secret name hidden. Behind any other name the reading goes on right there: an option is never another option's value."""
    at = 0
    while m := names.search(value, at):
        at = m.end()
        secret = _secret_header(m.group("name").strip("\\\"'"))
        got = (_ONE if secret else _QUOTED).match(value, at)
        word = got.group() if got else ""
        if not word or secret and (word.startswith(HIDDEN) or names is _OPTION and (word.startswith("--") or word[0] == "-" and secret_name(word))):
            continue
        new = HIDDEN if secret else _inside(word, lambda w: _values(names, w))
        value = value[:at] + new + value[got.end():]
        at += len(new)
    return value


def _inside(word: str, mask) -> str:
    """`mask` on a word, or on what stands between its quotes."""
    return word[0] + mask(word[1:-1]) + word[0] if len(word) > 1 and word[0] in "\"'" and word[-1] == word[0] else mask(word)


def _curl(value: str) -> str:
    """curl's login (`name:password`), cookies (`name=value`), headers and data. A file name has none of them."""
    at = 0
    while m := _CURL.search(value, at):
        at, quote, option = m.end(), m.group("open"), m.group("name").lstrip("-")
        if quote and not m.group("sep").startswith(quote):            # the value stands in the same quotes
            end = value.find(quote, at)
            word = value[at:end if end >= 0 else None]
        else:
            got = _ONE.match(value, at)
            word = got.group() if got else ""
        if not word or word.startswith("-"):
            continue
        kind = option[-1] if not m.group("name").startswith("--") else option[0]
        if kind in "ubc":
            new = HIDDEN if (":" if kind == "u" else "=") in word else word
        else:
            new = _inside(word, _headers if kind in "Hh" else lambda w: _values(_NAMED, w))
        value = value[:at] + new + value[at + len(word):]
        at += len(new)
    return value


def _bare(word: str) -> str:
    """A word without the quotes around it: `"--token"` is the option `--token`."""
    return word.strip("\"'")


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
        elif hide and not _bare(tok).startswith("--"):
            out.append(HIDDEN)
        elif _bare(tok).startswith("-"):
            flag, eq, value = tok.partition("=")
            out.append(f"{flag}={HIDDEN if secret_name(_bare(flag)) else text(value)}" if eq else text(tok))
        else:                                     # `-c name = value` and `NAME=value` are one value to the end of the word
            m = re.match(r"([A-Za-z_][\w.-]*)\s*=\s*(?=\S)", tok)
            out.append(m.group(0) + HIDDEN if m and secret_name(m.group(1)) else text(tok))
        hide = i not in keep and _bare(tok).startswith("-") and "=" not in tok and secret_name(_bare(tok))
    return out


def record(rec) -> bool:
    """Mask a stored record's command and title in place; True when that changed it. A command that is not a list of words is masked as text."""
    if not isinstance(rec, dict):
        return False
    title = rec.get("tab")
    if isinstance(title, str):
        rec["tab"] = text(title)
    return _command(rec) or rec.get("tab") != title


def _command(rec: dict) -> bool:
    argv = rec.get("argv")
    if isinstance(argv, list):
        safe = command(argv)
    elif isinstance(argv, str):
        safe = text(argv)
    else:
        return False
    rec["argv"] = safe
    return safe != argv


def startable(argv: list) -> tuple[list, list, str]:
    """(the command without what was hidden, what was left out, the option that stops it from being started, or ""). A hidden word is never run. A secret option goes
    with its value, and so does a first message. `--mcp-config` takes several values and goes with all of them: one left behind would be the first message.
    Any other option that held a secret may be a limit or an address, so the command is not started without it."""
    out, left_out, owner, gone = [], [], "", False
    for tok in argv:
        name = tok.partition("=")[0] if tok.startswith("-") else ""
        if name:
            owner, gone = "" if "=" in tok else name, False
        if gone:
            continue
        if HIDDEN not in tok:
            out.append(tok)
            continue
        option = name or owner
        if option and not secret_name(option) and option.strip("-") not in _HARMLESS:
            return out, [*left_out, option], option
        if not name and owner:
            while out.pop() != owner:
                pass
            gone = not secret_name(owner)
        left_out.append(option or "a message with a secret in it")
        owner = "" if secret_name(option) else owner
    return out, left_out, ""
