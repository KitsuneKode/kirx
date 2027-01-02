import { SearchLauncher } from './search-launcher';

export const FAQ = [
  ['Which coding agents does kirX recognise?', 'Claude Code, Codex, Gemini, Cursor, Devin and OpenCode are among the agents it recognises out of the box. Some other tools need a hook or a window title to report activity.'],
  ['Can an agent run a command without asking me?', 'kirX doesn’t approve requests on its own. Allow and Deny send your choice for the displayed request to the permission hook in Claude Code, Codex or Devin. Each agent still uses its own permission settings.'],
  ['Does my work leave this machine?', 'kirX checks agent status locally. Live quotas contact providers only if you turn them on. A remote workspace uses the Rex server you choose. Your coding agents use their own connections.'],
  ['What happens when I quit kitty?', 'Ordinary shells stop. A saved session brings back the layout and can offer to resume conversations. To keep programs running, use a Rex workspace and leave its server running.'],
  ['Do I need Wayland?', 'No. kirX runs on Linux with X11 or Wayland. The illustrated pane cards need kitty 0.51.1 and working shaders. Other setups can use regular pane headers.'],
  ['Can I keep tmux?', 'Yes. kirX passes through the keys tmux has bound while it has focus. You can keep your remote sessions in tmux.'],
] as const;

export function Faq() {
  return <section id="faq" className="bounds pair" aria-labelledby="questions">
    <div><h2 id="questions">Questions?</h2><SearchLauncher/></div>
    <div>{FAQ.map(([q,a]) => <details key={q}><summary>{q}</summary><p>{a}</p></details>)}</div>
  </section>;
}
