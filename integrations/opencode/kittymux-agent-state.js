// kittymux — OpenCode tells kittymux what it is doing, from its own events (no screen reading).
// Installed by `kittymux hooks --opencode --install` into ~/.config/opencode/plugins/; removed by `--remove`.
// GENERATED from kittymux's integrations/opencode/kittymux-agent-state.js — edit that file, then reinstall.
//
// It reports through bin/mux-status (the same path as Claude Code's hooks): working while a turn runs, waiting with the
// question when OpenCode asks for a permission or asks you a question, done when the turn ends, error when it failed (an
// abort of yours is neither). Only inside a kitty pane; a failure to report is ignored, so it can never block OpenCode.
import { spawn } from "node:child_process";

const MUX_STATUS = "@KITTYMUX_HOME@/bin/mux-status";
const childSessions = new Map(); // a subagent's session → its parent: only its questions reach the pane

const ended = new Set(); // sessions whose turn failed or was aborted: the session.idle that follows is not a completion
let current; // the session you last wrote to: session.error may come without a session id

function report(state, msg) {
  if (!process.env.KITTY_WINDOW_ID) return;
  try {
    const args = msg ? ["--msg", String(msg).slice(0, 200), state] : [state];
    const child = spawn(MUX_STATUS, args, { stdio: "ignore" });
    child.on("error", () => {});
  } catch {
    // never let reporting break OpenCode
  }
}

function permissionText(properties) {
  // phrased as a request ("Allow …?"), which is what kittymux reads as needing you rather than an idle notice
  const what = properties?.title ?? properties?.pattern ?? properties?.type;
  return typeof what === "string" && what.trim() ? `Allow ${what.trim()}?` : "Allow this?";
}

function askedText(properties) {
  const q = properties?.questions?.[0]?.question ?? properties?.question ?? properties?.title ?? properties?.message;
  return typeof q === "string" && q.trim() ? q.trim() : "OpenCode needs your answer";
}

function errorText(error) {
  const text = error?.data?.message ?? error?.message ?? error?.name;
  return typeof text === "string" && text.trim() ? text.trim() : "OpenCode reported an error";
}

export const KittymuxAgentStatePlugin = async () => {
  if (!process.env.KITTY_WINDOW_ID) return {};
  return {
    "chat.message": async ({ sessionID }) => {
      if (sessionID && childSessions.has(sessionID)) return;
      ended.delete(sessionID);
      current = sessionID;
      report("working");
    },
    event: async ({ event }) => {
      const type = event?.type;
      const properties = event?.properties ?? {};
      const info = properties.info;
      if (info?.id && info.parentID) childSessions.set(info.id, info.parentID);
      const sessionID = typeof properties.sessionID === "string" ? properties.sessionID : undefined;
      const child = sessionID && childSessions.has(sessionID);
      switch (type) {
        case "permission.asked":
          report("waiting", permissionText(properties)); // a subagent's request needs you too
          break;
        case "question.asked":
          report("waiting", askedText(properties));
          break;
        case "permission.replied":
        case "question.replied":
        case "question.rejected":
          report("working");
          break;
        case "tool.execute.before":
          if (child) break;
          ended.delete(sessionID); // it went on after the error (a retry)
          report("working");
          break;
        case "tool.execute.after":
          if (!child && !ended.has(sessionID)) report("working"); // a tool cut short by the abort finishes late
          break;
        case "session.error":
          if (child) break;
          ended.add(sessionID ?? current);
          if (properties.error?.name === "MessageAbortedError") report("idle"); // you stopped it
          else report("error", errorText(properties.error));
          break;
        case "session.idle":
          if (!child && !ended.has(sessionID)) report("done");
          break;
        case "session.deleted":
          ended.delete(sessionID);
          if (sessionID) childSessions.delete(sessionID);
          break;
        default:
          break;
      }
    },
  };
};
