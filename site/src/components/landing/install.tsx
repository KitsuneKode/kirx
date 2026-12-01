import { CopyButton } from '../copy-button';

/** The first command: a kitty of its own on this checkout, nothing installed, nothing of yours read or written; the folder goes when the window closes. */
export const TRY_CMD = 'git clone https://github.com/KitsuneKode/kittymux ~/kittymux && ~/kittymux/tools/try-trial.sh';
/** Look first, then install, in one line for people who are already sure. */
export const INSTALL_CMD = 'git clone https://github.com/KitsuneKode/kittymux ~/kittymux && ~/kittymux/install.sh';

const ROWS = [
  { step: '01', file: 'try-trial.sh', title: 'Try it without installing', cmd: TRY_CMD, note: 'Opens an isolated kitty with its own config and state. Your setup is never touched, and the trial folder is removed on close.' },
  { step: '02', file: 'install.sh', title: 'Install in 30 seconds', cmd: '~/kittymux/install.sh', note: 'Checks dependencies, backs up kitty.conf, adds include lines and links kirx (plus kittymux). Never overwrites your keys.' },
  { step: '03', file: 'preset rex', title: 'Get the screenshot look', cmd: 'kirx settings preset rex', note: 'Turns on the pixel sidebar, card beside the rail, cursor trail and split focus. Split focus needs shader-slang.' },
  { step: '04', file: 'doctor', title: 'Verify your setup', cmd: 'kirx doctor', note: 'Checks kitty version, socket path, key conflicts with Hyprland and agent hooks, and says how to fix anything off.' },
] as const;

/** A compact 2x2 terminal command deck: every command is visible in static HTML and copyable in one click. */
export function Install() {
  return (
    <section id="try" aria-labelledby="install-title" className="mx-auto w-full max-w-[1220px] scroll-mt-8 px-5 py-16 md:px-8 lg:py-22">
      <div className="flex flex-col justify-between gap-4 lg:flex-row lg:items-end">
        <h2 id="install-title" className="t-h2 max-w-[20ch]">Try it, then install it</h2>
        <p className="t-body max-w-[48ch] text-mute">Thirty seconds each. Linux, kitty 0.48 or newer, with <code className="t-mono rounded bg-card-hi px-1.5 py-0.5 text-xs text-ink">jq</code>, <code className="t-mono rounded bg-card-hi px-1.5 py-0.5 text-xs text-ink">python3</code>, <code className="t-mono rounded bg-card-hi px-1.5 py-0.5 text-xs text-ink">fzf</code> and <code className="t-mono rounded bg-card-hi px-1.5 py-0.5 text-xs text-ink">git</code>.</p>
      </div>

      <ol className="mt-10 grid gap-4 md:grid-cols-2">
        {ROWS.map((r) => (
          <li key={r.title} className="tile flex flex-col justify-between gap-4 rounded-[22px] p-5 sm:p-6">
            <div>
              <div className="flex items-center justify-between gap-2">
                <h3 className="t-h3">{r.title}</h3>
                <span className="font-mono text-xs font-semibold tabular-nums text-mute">{r.step}</span>
              </div>
              <p className="t-small mt-1.5 text-mute">{r.note}</p>
            </div>
            <div className="overflow-clip rounded-xl bg-[var(--code-bg)] text-[var(--code-fg)] shadow-[inset_0_1px_0_rgb(255_255_255/0.07),0_0_0_1px_rgb(0_0_0/0.2)]">
              <div className="flex items-center justify-between gap-2 border-b border-white/8 bg-white/[0.03] px-3.5 py-2">
                <span className="font-mono text-[11.5px] text-[var(--stage-muted)]">{r.file}</span>
                <CopyButton text={r.cmd} label="Copy" context={r.title} className="min-h-8 bg-white/10 px-3 text-xs text-[var(--code-fg)] hover:bg-white/18 sm:min-h-8" />
              </div>
              <pre className="t-mono whitespace-pre-wrap p-3.5 text-[0.8125rem] [overflow-wrap:anywhere]"><code><span className="text-pink" aria-hidden="true">$ </span>{r.cmd}</code></pre>
            </div>
          </li>
        ))}
      </ol>
    </section>
  );
}
