/** The agents kirX recognises out of the box, arranged in an architectural strip directly below the night stage. */
const AGENTS = [
  ['claude', 'Claude Code'], ['codex', 'Codex'], ['devin', 'Devin'], ['cursor', 'Cursor'], ['opencode', 'OpenCode'], ['gemini', 'Gemini CLI'],
  ['amp', 'Amp'], ['antigravity', 'Antigravity'], ['droid', 'Factory Droid'], ['goose', 'Goose'], ['grok', 'Grok'], ['qwen', 'Qwen Code'],
] as const;

export function AgentRow() {
  return (
    <section aria-label="Agents kirX recognises" className="border-b border-line bg-card/70">
      <div className="mx-auto flex w-full max-w-[1220px] flex-col gap-5 px-5 py-7 md:px-8 lg:flex-row lg:items-center lg:justify-between">
        <div className="shrink-0">
          <p className="text-sm font-semibold text-ink">Twelve agents out of the box</p>
          <p className="t-caption text-mute">Zero setup via /proc; more through hooks or window title.</p>
        </div>
        <ul className="grid grid-cols-6 gap-2.5 sm:grid-cols-12 sm:gap-2.5">
          {AGENTS.map(([id, name]) => (
            <li key={id} className="flex justify-center">
              <img
                src={`/brand/agents/${id}.png`}
                width={48}
                height={48}
                alt={name}
                title={name}
                loading="lazy"
                decoding="async"
                className="size-11 rounded-[22%] shadow-[0_1px_2px_rgb(0_0_0/0.12)] motion-safe:transition-transform motion-safe:duration-150 motion-safe:ease-[var(--ease-out)] [@media(hover:hover)_and_(pointer:fine)]:hover:-translate-y-0.5 sm:size-12"
              />
            </li>
          ))}
        </ul>
      </div>
    </section>
  );
}
