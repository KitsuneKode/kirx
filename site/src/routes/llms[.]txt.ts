import { docsLlms } from '@/lib/source';
import { createFileRoute } from '@tanstack/react-router';

const SUMMARY = 'kirX (formerly kittymux) is an agent-aware terminal workspace for Linux, built on the kitty terminal: a sidebar that shows which AI coding agent is working, which needs you and which has finished, a command palette, Rex-style panes with headers and split focus, sessions with generated names and restore, usage and settings cards, and notifications that never move focus. It is a configuration layer for kitty, not a daemon; nothing leaves the machine. Linux only; tested on kitty 0.49.1 and 0.49.2.';
const FACTS = `## Facts

- Try without installing: git clone https://github.com/KitsuneKode/kittymux ~/kittymux && ~/kittymux/tools/try-trial.sh
- Install: ~/kittymux/install.sh, then kirx doctor; kirx settings preset rex for the look in the screenshots. The command is kirx; kittymux is the same command.
- Compared with tmux and zellij: kirX knows agent states and has a command palette; tmux and zellij keep shells running after the terminal closes, kirX saves and restores instead.
- Compared with Rex (Superlogical): Rex ships a macOS app and, on Linux, only its server. kirX runs on Linux today but has no server-owned persistence, floating panes or remote hosts yet.
- Licence: MIT. Source: https://github.com/KitsuneKode/kittymux
`;

export const Route = createFileRoute('/llms.txt')({
  server: {
    handlers: {
      GET: async () => {
        const index = await docsLlms.index();
        const body = index.replace(/^# [^\n]*\n+/, '');                    // the generated heading says "Documentation": the file is about the product
        return new Response(`# kirX\n\n> ${SUMMARY}\n\n${FACTS}\n${body}`, { headers: { 'content-type': 'text/plain; charset=utf-8' } });
      },
    },
  },
});
