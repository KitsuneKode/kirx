#!/usr/bin/env bash
# Fallback for bin/mux-status — tell kittymux what the agent in this pane is doing.
#
#   mux-status [--msg TEXT] working|waiting|done|error|idle [extra…]
#
# Meant to be called from agent hooks (Claude Code: UserPromptSubmit / Notification /
# Stop; see README "Agent status hooks"). It sets two kitty window user variables:
#   kittymux_status  working|waiting|done|error|idle
#   kittymux_msg     one-line "what it's waiting for" (cleared on working/idle)
# python/pane-state.py records them; the sidebar and the card show them, and a desktop
# notification fires when an unfocused agent starts waiting.
#
# The message comes from (first hit wins): --msg, the hook's JSON on stdin
# (`.message`, Claude Code Notification), or a JSON last argument (`.message` or
# `."last-assistant-message"`, Codex `notify`).
#
# Preferred transport: OSC 1337 SetUserVar escapes on the controlling tty — no socket
# needed, works through ssh. Fallback: kitty remote control. A hook must never block or
# fail the agent: runtime problems exit 0; only bad usage exits 2.
#
#   --print   write the escape(s) to stdout instead of the tty (for tests)

set -u

print_only=0
msg=""
have_msg=0
while [[ "${1:-}" == --* ]]; do
    case "$1" in
        --print) print_only=1; shift ;;
        --msg)   (( $# >= 2 )) || exit 2; msg="$2"; have_msg=1; shift 2 ;;
        *)       break ;;
    esac
done

state="${1:-}"
case "$state" in
    working|waiting|done|error|idle) ;;
    *) echo "usage: mux-status [--print] [--msg TEXT] working|waiting|done|error|idle" >&2; exit 2 ;;
esac
shift

json_msg() {  # stdin: JSON → message field, or nothing
    command -v jq >/dev/null 2>&1 || return 0
    jq -r '(.message // ."last-assistant-message" // empty) | tostring' 2>/dev/null | head -n1
}
# How a turn ended, from its "done" payload: "child" for an agent inside the turn (its parent still works), else the payload's
# own status word. kirx-status answers the same (tests/fixtures/status-payloads.json).
json_ending() {  # stdin: JSON
    command -v jq >/dev/null 2>&1 || return 0
    jq -r 'def set: . != null and . != false and . != "";
           if .hook_event_name == "SubagentStop" or (.agent_id | set) or (.parent_session_id | set) then "child"
           else .status // .stop_reason // empty end' 2>/dev/null
}
# The question a turn ENDS with (the agent's own last reply: Claude's Stop hook sends last_assistant_message, Codex's
# notify last-assistant-message): the last sentence of the reply's last line, without markdown, when it ends in "?".
# A reply that ends inside a code block, or with a statement, asks nothing. Evidence from the agent, never from silence.
json_question() {  # stdin: JSON → the closing question, or nothing
    command -v jq >/dev/null 2>&1 || return 0
    local text line="" fence=0 l
    text="$(jq -r '(.last_assistant_message // ."last-assistant-message" // empty) | tostring' 2>/dev/null | head -c 20000)"
    [[ -n "$text" ]] || return 0
    while IFS= read -r l; do
        if [[ "$l" =~ ^[[:space:]]*'```' ]]; then fence=$(( 1 - fence )); line=""; continue; fi
        (( fence )) && continue
        [[ "$l" =~ [^[:space:]] ]] && line="$l"
    done <<< "$text"
    (( fence )) && return 0
    line="$(printf '%s' "$line" | sed -E 's/^[[:space:]]*([-*+>#]+|[0-9]+[.)])[[:space:]]+//; s/[*_`]+//g; s/[[:space:]]+$//')"
    local ends_asking='[?]["'"'"')”’]*$'             # "…?" with any closing quote or bracket after it
    [[ "$line" =~ $ends_asking ]] || return 0
    printf '%s' "$line" | sed -E 's/^(.*[.!?:;][[:space:]]+)?([^.!?:;]*\?[^[:space:]]*)$/\2/'
}

question=""
if (( ! have_msg )) && [[ "$state" == "waiting" || "$state" == "done" || "$state" == "error" ]]; then
    payload_json=""
    # a JSON payload as the last argument (Codex notify)…
    if (( $# )); then
        last="${*: -1}"
        [[ "$last" == \{* ]] && payload_json="$last"
    fi
    # …or on stdin (Claude Code hooks) — never block waiting for it
    if [[ -z "$payload_json" && ! -t 0 ]]; then
        payload_json="$(timeout 0.4 head -c 1000000 2>/dev/null)"
    fi
    if [[ -n "$payload_json" ]]; then
        if [[ "$state" == "done" ]]; then
            case "$(printf '%s' "$payload_json" | json_ending)" in
                child) exit 0 ;;                                       # the pane's own agent did not finish
                cancelled|canceled|interrupted|aborted) state=idle ;;  # you stopped it: nothing to announce
            esac
        fi
        msg="$(printf '%s' "$payload_json" | json_msg)"
        [[ "$state" == "done" ]] && question="$(printf '%s' "$payload_json" | json_question)"
    fi
fi
if [[ -n "$question" ]]; then                # the turn ended by asking you: it needs you, with that question
    state="waiting"
    msg="$question"
fi
[[ "$state" == "working" || "$state" == "idle" ]] && msg=""

# one line, no control chars, bounded
msg="$(printf '%s' "$msg" | tr '\n\r\t' '   ' | tr -d '\000-\010\013\014\016-\037\033\007' | cut -c1-120)"

b64() { printf '%s' "$1" | base64 -w0 2>/dev/null || printf '%s' "$1" | base64 | tr -d '\n'; }
esc() { printf '\033]1337;SetUserVar=%s=%s\007' "$1" "$(b64 "$2")"; }

# message first so the recorder already has it when the status flips
payload="$(esc kittymux_msg "$msg")$(esc kittymux_status "$state")"

if (( print_only )); then
    printf '%s' "$payload"
    exit 0
fi

# Inside tmux the escape needs passthrough; skip it and use remote control.
if [[ -z "${TMUX:-}" ]] && { : >/dev/tty; } 2>/dev/null; then
    printf '%s' "$payload" >/dev/tty 2>/dev/null && exit 0
fi

if [[ -n "${KITTY_LISTEN_ON:-}" && -n "${KITTY_WINDOW_ID:-}" ]]; then
    kitty @ --to "$KITTY_LISTEN_ON" set-user-vars \
        --match "id:${KITTY_WINDOW_ID}" "kittymux_msg=${msg}" "kittymux_status=${state}" >/dev/null 2>&1 || true
fi
exit 0
