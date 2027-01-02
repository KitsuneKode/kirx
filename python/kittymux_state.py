# kittymux state — what is an agent in this pane doing RIGHT NOW?
#
# Pure Python (no kitty imports; unit-tested). The watcher (pane-state.py) feeds it the pane's
# visible text and bookkeeping and stores the answer; every consumer (sidebar, card,
# `mux-agents.sh`) reads that one answer, so they can never disagree.
#
# Rules, borrowed from how t3code's sidebar resolves a thread (Sidebar.logic.ts):
#   * one ordered resolver — attention states outrank work, work outranks "completed";
#   * a state needs POSITIVE evidence. Silence is not "waiting": an agent that stopped
#     printing is usually just thinking, or finished;
#   * "done" means *unseen* completion — focusing the pane clears it;
#   * exhaustion (usage limit / quota) is its own state, not a flavour of "waiting".
#
# Order of importance (also used to roll several panes up into one tab/session):
#   limited > waiting > error > working > done > idle

import re
import unicodedata

STATES = ("limited", "waiting", "error", "working", "done", "idle")
PRIORITY = {"limited": 6, "waiting": 5, "error": 4, "working": 3, "done": 2, "idle": 1, "": 0}

# Agents whose TUIs draw "esc to interrupt"-style hints and permission prompts — for these
# the visible screen is the primary source of truth. Others (aider, crush, grok, unknown)
# only have hooks / title activity to go on.
SCREEN_AGENTS = frozenset({
    "claude", "codex", "cursor-agent", "cursor", "gemini", "opencode", "amp", "devin",
    "agy", "antigravity", "droid",
})

_TAIL_LINES = 14            # only the bottom of the screen: footers/prompts live there, stale output does not
_MARKER_GRACE = 1.5         # a positive marker keeps its state this long after it vanishes (repaint flicker)
_HOOK_GRACE = 4.0           # a hook said "working" but no marker has appeared yet (TUI still drawing)
_TITLE_FRESH = 6.0          # agents we cannot read: a title change this recent means "busy"
_HOOK_DONE_FRESH = 30.0     # a hook "done"/idle-"waiting" only means "just finished" while it is this recent; an old one is
                            # a leftover (window user vars outlive an agent) and would call a busy agent finished
_TURN_ABANDONED = 180.0     # a hook-announced turn with no Stop hook and no activity marker this long is dropped (Esc interrupts fire no Stop)
_HOOK_WAIT_FRESH = 300.0    # a hook-only "waiting" (no prompt on screen) is not held forever

_I = re.IGNORECASE
LIMITED_RE = re.compile(
    r"(?:usage|rate|weekly|daily|monthly|5-?hour|session)\s+limit\s+(?:reached|hit|exceeded)"
    r"|you(?:'|’)ve\s+(?:hit|reached)\s+(?:your|the)\s+[\w\s-]{0,20}limit"
    r"|quota\s+(?:exceeded|exhausted)|resource\s+has\s+been\s+exhausted"
    r"|credits?\s+(?:exhausted|depleted)|out\s+of\s+(?:acus?|credits)"
    r"|no\s+active\s+subscription",                         # Factory droid: "No active subscription found."
    _I)
WAITING_RE = re.compile(
    r"do\s+you\s+want\s+to\s+(?:proceed|make\s+this\s+edit|create|allow|run|apply|overwrite)"
    r"|would\s+you\s+like\s+to\s+(?:run|apply|proceed|allow)"
    r"|\(y/n\)|\[y/n\]|\(yes/no\)"
    r"|[❯›>]\s*1\.\s+yes"
    r"|esc\s+to\s+cancel\s*[·•|]\s*tab\s+to\s+amend"
    r"|enter\s+to\s+select\s*[·•|]"
    r"|press\s+enter\s+to\s+confirm"
    r"|(?:allow|approve)\s+(?:this|once|always)"
    r"|yes,\s+(?:and\s+)?(?:allow|don(?:'|’)t\s+ask)"
    r"|waiting\s+for\s+(?:your\s+)?(?:approval|permission|confirmation)"
    # first run in a folder: Antigravity's and Cursor Agent's trust prompts block until answered (captured live, 2026-11-12)
    r"|do\s+you\s+trust\s+the\s+contents\s+of\s+this"
    r"|[↑↓]+\s*/\s*[↑↓]+\s+navigate\s*[·•|]\s*enter\s+(?:to\s+)?(?:confirm|select)"
    r"|use\s+arrow\s+keys\s+to\s+navigate,?\s+enter\s+to\s+select"
    # the agents' own question tools (captured live): OpenCode's Questions panel, Cursor Agent's Clarifying Questions
    r"|[↑↓]+\s*select\s+enter\s+submit"
    r"|space\s+select\s*[·•|]\s*enter",
    _I)
WORKING_RE = re.compile(
    r"\besc(?:ape)?(?:\s+twice)?\s+to\s+(?:interrupt|cancel|stop)\b"
    r"|\bctrl\+c\s+to\s+(?:interrupt|stop|cancel)\b"
    r"|\besc\s+interrupt\b"
    # Devin swaps its input placeholder while it works ("Guide Devin while it works" vs "Ask Devin to build features…"):
    # present for the WHOLE turn, including moments when its "Thinking ·" line is not drawn
    r"|\bguide\s+devin\s+while\s+it\s+works\b"
    # Claude Code's spinner line, which newer versions print WITHOUT an "esc to interrupt" hint:
    # "· Undulating… (6m 52s · ↓ 35.8k tokens)"
    r"|[a-z][\w'’-]*(?:…|\.\.\.)\s*\(\s*(?:\d+\s*[hms]\s*)+(?:[·•]|\))"
    # a status line "Verb-ing … (12s •" with no ellipsis and no "esc" hint: Codex's "• Reviewing approval request (3s)"
    r"|^\W{0,3}[A-Z][a-z]+ing\b[^()\n]{0,50}\(\s*(?:\d+\s*[hms]\s*)+(?:[·•]|\))",
    _I)


# Text only an agent's IDLE composer draws. Devin swaps its input placeholder with its state ("Ask Devin to build features…"
# when idle, "Guide Devin while it works" while busy), so a busy marker printed ABOVE the idle placeholder is old output (a quoted
# Codex log, a pasted screen), never live work: what is drawn below it says the turn is over.
_IDLE_COMPOSER_RE = re.compile(r"\bask\s+devin\s+to\s+build\s+features\b", _I)
# Composers drawn ONLY while the agent is idle (captured live 2026-11-12: a question menu or panel replaces them), so a
# question-looking line above one is old text in a finished reply, not a prompt: Antigravity's footer, OpenCode's model line,
# Cursor Agent's bare composer (captured live 2026-11-13: "→ Add a follow-up" gains "ctrl+c to stop" while it works, and its
# approval menu replaces the composer, so the bare placeholder is drawn only while it is idle).
_IDLE_ONLY_RE = re.compile(r"^\?\s+for\s+shortcuts\b|\bBuild\s+·\s+.+\bOpenCode\s+·|^→\s+add\s+a\s+follow-up\s*$", _I)

# chrome only a real dialog draws: if one of these sits at or below a question, it IS the dialog even with a spinner nearby
_DIALOG_CHROME_RE = re.compile(
    r"\(esc\)|esc\s+to\s+cancel|enter\s+to\s+(?:confirm|select)|tab\s+to\s+amend|don(?:'|’)t\s+ask\s+again", _I)


# A menu's own chrome: the key-hint footer and its numbered options. They tell a dialog apart, but they're not what it asks:
# shown as the reason they read "Enter to select · ↑/↓ to navigate · Esc to cancel" (seen as a notification body).
_HINT_RE = re.compile(
    r"enter\s+to\s+(?:select|confirm|submit)|esc\s+to\s+(?:cancel|go\s+back|exit)|tab\s+to\s+amend|to\s+navigate|↑\s*/?\s*↓"
    r"|press\s+enter\s+to|select\s+enter\s+submit|space\s+select|esc\s+(?:to\s+)?(?:skip|dismiss)|next/submit", _I)
_OPTION_RE = re.compile(r"^[❯›>▶]?\s*(?:\d+[.)]\s|\[[ x✓]?\]\s)")                  # "1. Yes", "› [ ] alpha.txt"
_QUESTION_LABEL_RE = re.compile(r"^(?:question\s+\d+\s*(?:/|of)\s*\d+\s*:?\s*|\?\s+|\d+[.)]\s+)", _I)
_BOX = "│┃|╭╮╰╯─━┌┐└┘├┤▌▍▎▏▐ \t"           # box borders and quote bars (Claude Code draws ▌ before a question)


def _question_above(lines: list, i: int, reach: int = 14) -> str:
    """The question a menu asks: the nearest line above `i` that ends in "?" or reads like a request, skipping
    the menu's chrome (hints, numbered options, box borders). '' when there is none: better no reason than chrome."""
    for j in range(i - 1, max(-1, i - 1 - reach), -1):
        q = lines[j].strip(_BOX)
        if not q or _HINT_RE.search(q):
            continue
        if _OPTION_RE.match(q) and not q.endswith("?"):      # an option; a NUMBERED question ("1. Should…?") is the question
            continue
        if q.endswith("?") or WAITING_RE.search(q) or re.search(r"\b(?:allow|approve|confirm|choose|select|pick|which)\b", q, _I):
            # a question that wrapped: "Question 1/1: Should … or" / "beta.txt?" — join the lines it ran over
            k = j
            while k > 0 and q[:1].islower():
                prev = lines[k - 1].strip(_BOX)
                if not prev or prev.endswith((".", "?", "!", ":")) or _HINT_RE.search(prev) or _OPTION_RE.match(prev):
                    break
                q, k = prev + " " + q, k - 1
            return _QUESTION_LABEL_RE.sub("", q).strip()
    return ""


def _reason(lines: list, i: int) -> str:
    """The line to show for a match at `i`: itself, unless it is menu chrome; then the question above it."""
    line = lines[i].strip(_BOX)
    if _HINT_RE.search(line) or _OPTION_RE.match(line):
        return _question_above(lines, i)
    return line


def classify_screen(text: str) -> tuple[str, str]:
    """(marker, line) for the bottom of a pane's screen: marker is one of
    "limited" | "waiting" | "working" | "" (nothing recognisable); line is the matching
    line (stripped, bounded) so it can be shown as the reason.

    A question/limit match only counts when no activity hint is drawn BELOW it (unless dialog chrome such
    as "esc to cancel" is there too): a real prompt or limit notice is the last thing on screen (the agent
    stops animating), while the same words inside the agent's own reply scroll above a live spinner.
    Without this, an agent explaining "(y/n)" or "usage limit reached" while it works looked like a
    request for you."""
    lines = [ln.strip() for ln in (text or "").splitlines() if ln.strip()][-_TAIL_LINES:]
    working_at = next((i for i in range(len(lines) - 1, -1, -1) if WORKING_RE.search(lines[i])), -1)
    idle_at = next((i for i in range(len(lines) - 1, -1, -1) if _IDLE_COMPOSER_RE.search(lines[i])), -1)
    idle_only_at = next((i for i in range(len(lines) - 1, -1, -1) if _IDLE_ONLY_RE.search(lines[i].strip("┃│ \t"))), -1)
    if idle_at > working_at:
        working_at = -1                            # the busy marker is stale: the idle composer is drawn below it
    for marker, rx in (("limited", LIMITED_RE), ("waiting", WAITING_RE), ("working", WORKING_RE)):
        # a prompt's question sits above its options, so the first match is the reason to show;
        # for activity hints the nearest-the-bottom one is the live one
        for i in (range(len(lines)) if marker == "waiting" else range(len(lines) - 1, -1, -1)):
            if rx.search(lines[i]):
                if marker == "working" and idle_at > i:
                    break                          # stale: an idle composer is drawn below this busy marker
                if marker != "working" and working_at > i and not any(_DIALOG_CHROME_RE.search(x) for x in lines[i:]):
                    if marker == "waiting":        # activity below it: stale output. The waiting scan runs top-down, so a live
                        continue                   # prompt can still sit below the busy line (Fable on #58)
                    break                          # limited scans bottom-up: everything left is higher, older
                if marker == "waiting" and idle_only_at > i and not any(_DIALOG_CHROME_RE.search(x) for x in lines[i + 1:]):
                    continue                       # the idle composer below it, no dialog chrome under it: old text in a reply;
                                                   # keep looking: a live prompt can still sit further down (CodeRabbit on #53)
                return marker, (_reason(lines, i) if marker == "waiting" else lines[i])[:160]
    return "", ""


_COMPOSER = {"claude": "❯", "codex": "›", "agy": ">"}
_RULE_RE = re.compile(r"^──.*──$")                      # a name can sit in it
_FOOTER_RE = re.compile(r"\? for shortcuts|⏵⏵ |⏸ |shift\+tab to cycle|esc to interrupt|context left", _I)
_CHOICE_RE = re.compile(r"[\[(]\w[\])]\w|\by(?:es)?\s*[/|]\s*no?\b", _I)      # a menu on one row: [y/n], (Y/n), [Y]es [N]o, yes/no


def _footer(rows: list) -> bool:
    """Whether only an agent's footer stands here: rows it is known to draw, and at most one other, your status line. A menu needs two rows or more."""
    return (all(r.startswith(("  ", "? for shortcuts")) and not r.endswith("?") and not _OPTION_RE.match(r.strip()) and not _HINT_RE.search(r)
                and not _CHOICE_RE.search(r) for r in rows)
            and sum(not _FOOTER_RE.search(r) for r in rows) <= 1)


def composer(agent: str, text: str, cols: int = 80) -> bool:
    """Whether the box you type in is the last thing on screen, drawn as that agent draws it: Claude's and Antigravity's line between two rules,
    Codex's with a blank line on each side, and nothing but the footer under it. A menu marks its choice with the same sign, an old message keeps it, and a menu can open
    under an old box, so the sign alone proves nothing. Anything else is False: shell mode, a list, a draft with its own line breaks, an agent not
    listed. A draft may run on where the line was full, and may start with "1. ": a menu would have its second choice under that."""
    if agent not in _COMPOSER or classify_screen(text)[0] == "waiting":
        return False
    lines = [line.rstrip(" \t\xa0") for line in (text or "").rstrip().split("\n")]
    at = next((i for i in range(len(lines) - 1, 0, -1) if lines[i].startswith(_COMPOSER[agent])), 0)
    draft = lines[at][1:].lstrip(" \xa0")
    if not at or (_OPTION_RE.match(draft) and not re.match(r"1[.)]\s", draft)):
        return False
    end = at + 1
    while (cols >= 40 and end < len(lines) and lines[end].startswith("  ") and not _OPTION_RE.match(lines[end].strip())
           and _cells(lines[end - 1]) + 1 + _cells(lines[end].split()[0]) >= cols - 4):
        end += 1
    if agent != "codex":
        return bool(_RULE_RE.match(lines[at - 1]) and end < len(lines) and _RULE_RE.match(lines[end]) and _footer(lines[end + 1:]))
    return not lines[at - 1] and end + 1 < len(lines) and not lines[end] and _footer(lines[end + 1:])


_EDGE_RE = re.compile(r"^[\s╭╮╰╯─━┌┐└┘├┤┬┴┼═]*[─━═][\s╭╮╰╯─━┌┐└┘├┤┬┴┼═]*$")   # a rule or a box's top/bottom: chrome as wide as the pane


_BARE_RE = re.compile(r"\s*Would you like to .*\?\s*$")      # Codex draws no edge above its menu: this question is the first row of it


def _request_bounds(text: str):
    """(rows, top, first) of a waiting prompt's request: the screen's rows, the dialog's top row and the first prompt row; None
    when no prompt is on screen."""
    if classify_screen(text)[0] != "waiting":
        return None
    lines = (text or "").split("\n")              # rows only: splitlines() would also split at U+2028 and the like inside a command
    first = next((i for i, ln in enumerate(lines) if WAITING_RE.search(ln)), None)
    if first is None:
        return None
    top = next((i + 1 for i in range(first - 1, -1, -1) if _EDGE_RE.match(lines[i])), first if _BARE_RE.match(lines[first]) else 0)
    return lines, top, first


REQUEST_MAX = 2000                      # the longest request a card holds whole (kittymux_inbox keeps a bound body to it)
CONTINUED = "↪"                         # the card's mark on a row it wrapped itself (kittymux_answer.request_lines): never request text
_UNSHOWN = {"Cc", "Cf", "Zl", "Zp", "Co", "Cn", "Cs"}   # controls, format (zero-width, bidi), separators, private-use, unassigned


def request_card(text: str) -> tuple:
    """(rows, loss): what an Inbox card shows of the request a prompt makes, and why it cannot show it exactly ('' when it can).
    The rows are request_text's rows, the very string the binding fingerprints: kitty's text has a line break only where a row
    really ends (a row the pane wrapped comes back whole), so each row stays its own line on the card and nothing joins them. The
    only change is a uniform dedent (the indentation every row shares), so each row keeps its indentation relative to the others.
    `loss`, when not '', makes the event Jump-only (kittymux_answer.jump_only_reason):
      - 'chars': a control, format (zero-width, bidi), separator, private-use or unassigned character, or the card's own wrap mark;
      - 'spacing': a tab, a run of spaces after a row's indentation, or a space at a row's end (cards never show those exactly;
        a box's padding before its right side is one, so a boxed dialog is Jump-only);
      - 'long': longer than REQUEST_MAX, which the event does not keep whole.
    It errs toward Jump: a false Jump-only only means opening the pane; a false Allow answers a request the card does not show."""
    request = request_text(text)
    if not request:
        return [], ""
    rows = request.split("\n")
    losses = set()
    for row in rows:
        if CONTINUED in row or any(unicodedata.category(ch) in _UNSHOWN for ch in row if ch != "\t"):
            losses.add("chars")
        body = row.lstrip(" ")
        if "\t" in row or "  " in body or body != body.rstrip(" ") or (row and not body):
            losses.add("spacing")
    if len(request) > REQUEST_MAX:
        losses.add("long")
    indent = min((len(row) - len(row.lstrip(" ")) for row in rows if row.strip(" ")), default=0)
    loss = next((code for code in ("chars", "spacing", "long") if code in losses), "")
    return [row[indent:] for row in rows], loss


def request_text(text: str) -> str:
    """The whole request a waiting prompt makes, exactly as drawn: from the dialog's top (the rule or box edge above the first prompt
    line, or Codex's own first row, else the screen's top) to the screen's bottom, so the tool, the command or path, the question and the options are all in it.
    Lines are kept exactly as kitty holds them: every drawn cell, space and tab, at a line's end too ("build  " then "cache" is not
    "build " then "cache"); cells nothing was drawn in, or erased, are absent from kitty's text already (tests/smoke_answer.sh checks
    it on every supported kitty). Only the empty rows under the request are dropped. The agents wrap their own text, so a redraw at
    another width reads differently: the binding keeps the pane's width too and refuses a resized pane (kittymux_answer.plan).
    '' when no prompt is on screen. Only its fingerprint is kept (kittymux_inbox.prompt_fp)."""
    bounds = _request_bounds(text)
    if bounds is None:
        return ""
    lines, top, _first = bounds
    rows = lines[top:]
    while rows and not rows[-1]:
        rows.pop()
    return "\n".join(rows)


# A hook "waiting" is a real request when its message reads like one. Claude also fires a
# Notification ~60 s after it finishes ("Claude is waiting for your input") — that is idleness, not a
# request, and must not turn a finished agent into a permanent "!".
_REQUEST_RE = re.compile(r"permission|approv|confirm|needs\s+your|\ballow\b|proceed|authori[sz]|\?\s*$", _I)


# ── what a working agent is doing (plan 016 §2): the second line of a working row ─────────────────────────────────────
ACTIVITY_MAX = 48
_TOOL_LOOKBACK = 30                                  # lines above the busy line: further up is an earlier step, not this one
_STEP_RE = re.compile(r"^[⏺●•] ")                    # a new step, drawn at column 0 (Claude: ⏺ on macOS, ● elsewhere; Codex: •)
# Claude's tool call: "● Bash(npm test)", "● github - create_issue (MCP)(title: …)"; a name never ends in a space before "("
_TOOL_CALL_RE = re.compile(r"^[⏺●] ((?:[^()\n]|\(MCP\)){1,60}?)(?<! )\((.*?)\)?\s*$")
_PLACEHOLDER_RE = re.compile(r"\bguide\s+devin\s+while\s+it\s+works\b", _I)    # the marker in an input box, not a busy line
_SPINNER_RE = re.compile(r"^\s*[^\w\s]{1,3}\s+([A-Z][\w'-]{1,30}(?:…|\.\.\.))")      # "✻ Pondering… (3s)"
_HINTS_RE = re.compile(r"(?:shift|ctrl|alt|cmd|meta)\+\w|\bto\s+cycle\b|\baccept\s+edits\b|\bbypass\s+permissions\b"
                       r"|\bplan\s+mode\b|⏵", _I)                        # a footer of key hints or a mode label
_CLOCK_TOKEN_RE = re.compile(
    r"^(?:"
    r"\d+(?:\.\d+)?[hms]"                 # 12s, 2m, 1.5h — no space before unit so "Port 8 m wide" stays intact
    r"|\d{1,2}:\d{2}(?::\d{2})?"          # 1:23, 01:02:03
    r"|\d+(?:\.\d+)?%"                    # 42%, 99.5%
    r"|\d+/\d+"                           # 3/10
    r"|[↑↓]\d[\d,.]*[kKmM]?"              # ↓1.2k, ↑500
    r")$",
    _I,
)
_COUNT_NUM_RE = re.compile(r"^[↑↓]?\d[\d,.]*[kKmM]?$")
_PAREN_HINT_RE = re.compile(r"\besc\b|ctrl\+c|\binterrupt\b|\bcancel\b", _I)
_PAREN_SINGLE_COUNT_RE = re.compile(r"^\d+[a-z]?$", _I)   # Devin's "(1180c)" or "(42)"
_BRACKET_RE = re.compile(r"\(([^()]*)\)|\[([^\[\]]*)\]")
_LEAD_RE = re.compile(r"^[^\w(\[\"']+")
_TRAIL_RE = re.compile(r"[\s·•,:;|-]+$")
_SAYS_NOTHING = frozenset({"working", "working…", "working..."})
_CTRL_CHARS = {c: " " for c in list(range(0, 32)) + [127] + list(range(0x80, 0xA0))}


def _cell(ch: str) -> int:
    if unicodedata.combining(ch) or unicodedata.category(ch) in ("Mn", "Me", "Cf"):
        return 0
    return 2 if unicodedata.east_asian_width(ch) in ("W", "F") else 1


def _cells(text: str) -> int:
    """Terminal cells a line takes (wide characters two, combining marks none), without kitty's wcswidth: this module
    also runs under system Python."""
    return sum(_cell(ch) for ch in text)


def _bounded(text: str) -> str:
    text = " ".join(text.translate(_CTRL_CHARS).split())
    if _cells(text) <= ACTIVITY_MAX:
        return text
    out, used = [], 0
    for ch in text:
        w = _cell(ch)
        if used + w > ACTIVITY_MAX - 1:                        # one cell is the ellipsis's
            break
        out.append(ch)
        used += w
    return "".join(out).rstrip() + "…"


_ENV_ASSIGN_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*=")
_URL_CRED_RE = re.compile(r"://[^/\s:@]+:[^@\s]+@")


def _secretish(text: str) -> bool:
    import kittymux_journal as J
    low = text.lower()
    return any(w in low for w in J._SECRET_FLAG) or bool(J._SECRET_VALUE.search(text)) or bool(_URL_CRED_RE.search(text))


def _redact(text: str) -> str:
    """Words for the bar with no secret in them: text carrying a secret-looking word or value keeps only its first plain
    word ("curl …"). Leading `NAME=value` assignments are skipped, and a word that looks secret itself is never kept."""
    text = " ".join(text.split())
    if not _secretish(text):
        return text
    words = text.split()
    while words and _ENV_ASSIGN_RE.match(words[0]):
        words.pop(0)
    first = words[0] if words else ""
    return f"{first} …" if first and not _secretish(first) else "…"


def _is_clock_phrase(seg: str, *, allow_bare: bool = False) -> bool:
    """True when every word in `seg` is an elapsed clock, token counter, fraction or percentage (strictly O(n))."""
    words = seg.split()
    if not words:
        return True
    if allow_bare and len(words) == 1 and _PAREN_SINGLE_COUNT_RE.match(words[0]):
        return True
    i, n = 0, len(words)
    while i < n:
        w = words[i]
        if _CLOCK_TOKEN_RE.match(w):
            i += 1
        elif i + 2 < n and w.isdigit() and words[i + 1] == "/" and words[i + 2].isdigit():
            i += 3
        elif w in ("↑", "↓") and i + 1 < n and _COUNT_NUM_RE.match(words[i + 1]):
            i += 2
            if i < n and words[i].lower() in ("token", "tokens"):
                i += 1
        elif _COUNT_NUM_RE.match(w) and i + 1 < n and words[i + 1].lower() in ("token", "tokens"):
            i += 2
        else:
            return False
    return True


def _strip_bracket(m: re.Match) -> str:
    inner = (m.group(1) if m.group(1) is not None else m.group(2)).strip()
    if not inner or _PAREN_HINT_RE.search(inner):
        return " "
    if all(_is_clock_phrase(part, allow_bare=True) for part in re.split(r"[·•|,;]", inner)):
        return " "
    return m.group(0)


def _strip_clocks(s: str) -> str:
    """Drop elapsed timers, token counters and progress fractions in O(n) so clock-only ticks never look like a new step."""
    s = _BRACKET_RE.sub(_strip_bracket, s)
    parts = re.split(r"([·•|])", s)
    kept: list[str] = []
    sep = ""
    for i, part in enumerate(parts):
        if i % 2 == 1:
            sep = part
            continue
        text = " ".join(part.split())
        if not text or _is_clock_phrase(text):
            continue
        if kept:
            kept.append(f" {sep} ")
        kept.append(text)
    words = "".join(kept).split()
    while words:
        if _CLOCK_TOKEN_RE.match(words[-1]):
            words.pop()
        elif len(words) >= 3 and words[-3].isdigit() and words[-2] == "/" and words[-1].isdigit():
            del words[-3:]
        elif len(words) >= 2 and words[-1].lower() in ("token", "tokens") and _COUNT_NUM_RE.match(words[-2]):
            del words[-2:]
            if words and words[-1] in ("↑", "↓"):
                words.pop()
        elif len(words) >= 2 and words[-2] in ("↑", "↓") and _COUNT_NUM_RE.match(words[-1]):
            del words[-2:]
        else:
            break
    return _TRAIL_RE.sub("", _LEAD_RE.sub("", " ".join(words)))


def _busy_words(line: str) -> str:
    """A busy line without its spinner, timer, token count and interrupt hint: "✻ Pondering… (12s · esc to interrupt)" →
    "Pondering…". '' when nothing but the busy marker is left (a bare "Working"), or when it is a footer of key hints."""
    s = " ".join(line.translate(_CTRL_CHARS).split())
    s = _BRACKET_RE.sub(_strip_bracket, s)
    s = WORKING_RE.sub(" ", s)
    s = _strip_clocks(s)
    return "" if not s or s.lower() in _SAYS_NOTHING or _HINTS_RE.search(s) else s


def _safe_call(name: str, args: str) -> str:
    """A tool call for the bar, with no secret in it: a name or arguments carrying a secret-looking word or value keep only
    their first plain word ("Bash: curl …"). The bar is always on screen, for every tab."""
    name, args = _redact(name), _redact(args)            # the name too: its pattern accepts "API_KEY=<value>"
    return f"{name}: {args}" if args.strip() else name


def activity(text: str, line: str = "") -> str:
    """What a working agent is doing, from its screen, in one bounded clean line ('' when the screen does not say).
    The busy line is the lowest one in the classifier's tail (`_TAIL_LINES`), skipping an input box's placeholder. Above it,
    the newest step speaks only if it is a tool call (Claude: "Bash: npm test"); prose or a finished summary does not, and
    the search stops there. Otherwise the busy line's own words ("Running tests"), or, when that line is only a footer of
    key hints, the spinner verb above it. `line` is accepted for the caller's convenience and not trusted: a status that
    came from a report can carry a stale prompt."""
    raw = [ln for ln in (text or "").splitlines() if ln.strip()]
    tail_from = max(0, len(raw) - _TAIL_LINES)
    busy = next((i for i in range(len(raw) - 1, tail_from - 1, -1)
                 if WORKING_RE.search(raw[i]) and not _PLACEHOLDER_RE.search(raw[i])), None)
    if busy is None:
        return ""
    for j in range(busy - 1, max(-1, busy - 1 - _TOOL_LOOKBACK), -1):
        if _STEP_RE.match(raw[j]):
            m = _TOOL_CALL_RE.match(raw[j].rstrip())
            if m:
                return _bounded(_safe_call(m.group(1), m.group(2)))
            break
    words = _busy_words(raw[busy])
    if words or not _HINTS_RE.search(raw[busy]):
        return _said(words)
    for j in range(busy - 1, max(-1, busy - 4), -1):             # the busy line was a footer: the spinner sits just above
        m = _SPINNER_RE.match(raw[j])
        if m:
            return _said(m.group(1))
    return ""


def wait_kind(rec, text):
    """Describe an established wait. No inbox default and no inference from silence."""
    if rec and rec.get("state") == "blocked" and rec.get("kind"):
        kind = rec["kind"]
    else:
        import kittymux_inbox
        kind = kittymux_inbox.classify_text("", text)[0]
    return kind if kind in ("permission", "question") else ""


def scanned_activity(marker, text, rec, previous):
    """Prefer the visible busy line. A report may supply its own message, never the classifier's stale line."""
    if marker == "working" and text:
        return activity(text)
    if rec and rec.get("state") == "working" and rec.get("msg"):
        return report_activity(rec["msg"])
    return previous.get("activity", "") if previous.get("state") == "working" else ""


def report_activity(message: str) -> str:
    """Only the explicit message of an OSC working record, with the same limits as a screen step."""
    words = _strip_clocks(" ".join(message.translate(_CTRL_CHARS).split()))
    return "" if not words or words.lower().rstrip(".… ") in _SAYS_NOTHING else _said(words)


def _said(words: str) -> str:
    """Screen words for the row, through the credential filter; '' (the row says "Working") when nothing safe is left."""
    words = _redact(words)
    return "" if words in ("", "…") else _bounded(words)


def is_request(msg: str) -> bool:
    return bool(msg and _REQUEST_RE.search(msg) and not re.search(r"waiting\s+for\s+your\s+input", msg, _I))


_RESET_IN_RE = re.compile(r"(?:resets?|available|try\s+again)\s+in\s+((?:\d+\s*[dhms]\s*)+)", _I)
_RESET_AT_RE = re.compile(r"(?:resets?|available|try\s+again)\s+(?:at\s+)?(\d{1,2})(?::(\d{2}))?\s*(am|pm)\b", _I)
_UNIT_S = {"d": 86400, "h": 3600, "m": 60, "s": 1}


def limit_hint(text, now: float, tz_offset_s: float = 0.0):
    """(epoch, relative, hint) for the bottom-most reset hint in `text`, or (None, False, ""). `relative` is True for "in 2h 30m": its epoch
    moves with the clock, so the caller must take it ONCE per message (`hint` is the matched words, to tell one message from the next).
    A clock time ("try again at 9:21 PM") read at 9:30 PM is the reset that already happened, not tomorrow's: it resolves to the occurrence
    NEAREST to `now`, since a clock-time limit never lasts more than 12 hours. Never raises; best effort by design."""
    try:
        flat = " ".join(str(text or "")[-4000:].split())
        best, found = -1, (None, False, "")
        for m in _RESET_IN_RE.finditer(flat):
            total = sum(int(n) * _UNIT_S[u.lower()] for n, u in re.findall(r"(\d+)\s*([dhms])", m.group(1), _I))
            if total > 0 and m.start() > best:
                best, found = m.start(), (now + total, True, m.group(0).lower())
        for m in _RESET_AT_RE.finditer(flat):
            hour, minute = int(m.group(1)), int(m.group(2) or 0)
            if not 1 <= hour <= 12 or minute > 59 or m.start() <= best:
                continue
            hour = hour % 12 + (12 if m.group(3).lower() == "pm" else 0)
            local = now + tz_offset_s
            target = local - (local % 86400) + hour * 3600 + minute * 60
            candidates = (target - 86400, target, target + 86400)
            best, found = m.start(), (min(candidates, key=lambda c: abs(c - local)) - tz_offset_s, False, m.group(0).lower())
        return found
    except Exception:
        return None, False, ""


def limit_reset(text, now: float, tz_offset_s: float = 0.0) -> float | None:
    """When the usage limit named in `text` lifts, as epoch seconds, or None (see limit_hint)."""
    return limit_hint(text, now, tz_offset_s)[0]


def _why(entry: dict, state: str, text: str) -> str:
    """Record WHY the resolver answered `state` (the private `why` key; `kittymux explain` shows it) and return it. Static strings only, so
    they never make the published verdict change when nothing else did."""
    entry["why"] = text
    return state


def resolve(entry: dict, agent: str | None, marker: str, now: float, focused: bool) -> str:
    """The pane's state: limited | waiting | error | working | done | idle | "" (no agent).

    `entry` is the watcher's bookkeeping dict for the window. This function keeps a few private
    keys in it (`marker`, `marker_ts`, `seen_working`, `unseen`, `ack_ts`, `why`, …) — its only mutation —
    so it can debounce and remember an unseen completion between calls."""
    if not agent:
        return ""
    explicit = entry.get("status") or ""
    ts_status = float(entry.get("ts_status") or 0)

    if agent not in SCREEN_AGENTS:
        # an agent whose TUI we cannot read: hooks if it has them, else recent title activity
        if explicit == "error":
            return _why(entry, "error", "it reports an error (OSC 7501 or its hook)")
        if explicit == "done":
            if focused:
                entry["ack_ts"] = ts_status
            seen = entry.get("ack_ts") == ts_status
            return _why(entry, "idle" if seen else "done", "its done hook fired" + (" and you have seen it" if seen else ", unseen"))
        if explicit in STATES:
            return _why(entry, explicit, f"its hook says {explicit} (this agent's screen is not read)")
        ts_title = float(entry.get("ts_title") or 0)
        busy = bool(ts_title and (now - ts_title) < _TITLE_FRESH)
        return _why(entry, "working" if busy else "idle", "its title changed a moment ago" if busy else "no hook and no title activity")

    if marker:
        entry["marker"], entry["marker_ts"] = marker, now
    else:
        held = entry.get("marker") or ""
        if held and now - float(entry.get("marker_ts") or 0) < _MARKER_GRACE:
            marker = held                          # a one-frame gap while the TUI repaints

    if marker in ("limited", "waiting"):
        entry["seen_working"], entry["unseen"] = False, False
        return _why(entry, marker, "the screen shows a usage-limit message" if marker == "limited"
                    else "it reports it is blocked (OSC 7501)" if entry.get("reported_blocked")
                    else "the screen shows a permission/question prompt")
    if marker == "error":
        entry["seen_working"], entry["unseen"] = False, False
        return _why(entry, "error", "it reports an error (OSC 7501 or its hook)")
    # An explicit stop without completion (e.g. cancellation) supersedes the
    # preceding spinner and a final repaint. Later work still counts on its own.
    if explicit == "idle" and ts_status and ts_status + _MARKER_GRACE >= float(entry.get("marker_ts") or 0):
        entry["seen_working"], entry["unseen"], entry["hook_turn"] = False, False, False
        return _why(entry, "idle", "the agent returned to idle without a completion")

    if explicit == "working" and ts_status > float(entry.get("hook_turn_ts") or 0):
        entry["hook_turn"], entry["hook_turn_ts"] = True, ts_status    # a hook announced this turn: its Stop hook ends it
    if marker == "working":
        entry["seen_working"], entry["unseen"], entry["completed"] = True, False, False
        if explicit == "waiting":
            # Resumed work proves this particular permission request was handled.
            entry["handled_wait_ts"] = ts_status
        return _why(entry, "working", "it reports it is working (OSC 7501)" if entry.get("reported_working") else "the screen shows a busy marker")

    # nothing recognisable on screen
    if explicit == "working" and now - ts_status < _HOOK_GRACE:
        return _why(entry, "working", "its hook said working and the TUI has not drawn yet")
    if (explicit == "waiting" and entry.get("handled_wait_ts") != ts_status
            and is_request(entry.get("msg", "")) and now - ts_status < _HOOK_WAIT_FRESH):
        return _why(entry, "waiting", "its hook asked for you and nothing on screen contradicts it")
    if entry.get("hook_turn") and now - float(entry.get("marker_ts") or 0) > _TURN_ABANDONED:
        entry["hook_turn"] = False                 # no Stop hook and quiet for minutes: interrupted, not finished
    if entry.pop("seen_working", False):
        # it was busy and now is not. When a hook announced the turn (UserPromptSubmit), the agent itself says when it
        # ends (Stop hook) — a quiet screen between tool calls, a repaint or an interrupt is not a completion.
        # Agents without hooks are judged by the screen alone.
        if not entry.get("hook_turn"):
            entry["unseen"], entry["completed"] = True, True
            entry["unseen_cause"] = "the screen was busy and went quiet (no hook announced this turn)"
            entry["done_source"] = "screen"                # an inference: low confidence
    stop_hook = explicit == "done"
    idle_hook = explicit == "waiting" and bool(ts_status) and not is_request(entry.get("msg", "")) and not entry.get("completed")
    if (stop_hook or idle_hook) and now - ts_status < _HOOK_DONE_FRESH:
        # a Stop hook, or an idle notification (not a request) when no completion was reported yet: the agent
        # finished and is waiting for its next prompt — an unseen completion until you look at it. Only while the
        # hook is fresh: an old one is a leftover and must not turn a repaint gap into "finished". A permission
        # request you already answered is NOT this: it is why the agent was waiting, not that it finished.
        if entry.get("ack_ts") != ts_status:
            entry["unseen"], entry["completed"] = True, True
            entry["unseen_cause"] = "its Stop hook fired" if stop_hook else "its idle notice arrived and no completion was reported yet"
            entry["done_source"] = "agent"                 # the agent said so itself (hook or its own notification): high confidence
        if stop_hook:
            entry["hook_turn"] = False
    if focused:
        entry["unseen"] = False                    # you are looking at it
        entry["ack_ts"] = ts_status
    if entry.get("unseen"):
        return _why(entry, "done", entry.get("unseen_cause") or "an unseen completion")
    if entry.get("hook_turn"):
        return _why(entry, "idle", "quiet, but a hook announced the turn: only its Stop hook can finish it")
    return _why(entry, "idle", "you are looking at it" if focused else "quiet: nothing on screen and no fresh hook")
