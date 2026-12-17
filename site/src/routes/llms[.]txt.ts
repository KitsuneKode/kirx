import { docsLlms } from '@/lib/source';
import { createFileRoute } from '@tanstack/react-router';

const SUMMARY = 'kirX (formerly kittymux) is an agent-aware terminal workspace for Linux, built on the kitty terminal: a sidebar that shows which AI coding agent is working, which needs you and which has finished, a command palette, panes with headers and split focus, sessions with generated names and restore, usage and settings cards, and notifications that never move focus. Start with kirx palette and choose Settings for switches. Linux only, kitty tested range 0.49.1–0.51.1.';
const FACTS = `## Facts

- Try without installing: git clone https://github.com/KitsuneKode/kirx ~/kirx && ~/kirx/tools/try-trial.sh
- Install: ~/kirx/install.sh, then kirx doctor; kirx settings preset kirx for the look in the screenshots. The command is kirx; kittymux is the same command.
- Ordinary sessions save the layout and can resume agent conversations. For processes that outlive kitty, use the optional Rex persistence backend. Attach to a running server with kirx rex workspace.
- Floating panes use separate kitty windows. Placement depends on the window manager.
- Licence: MIT. Source: https://github.com/KitsuneKode/kirx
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
