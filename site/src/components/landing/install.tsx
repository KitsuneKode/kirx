import { CopyButton } from '../copy-button';

/** The first command: a kitty of its own on this checkout, nothing installed, nothing of yours read or written; the folder goes when the window closes. */
export const TRY_CMD = 'git clone https://github.com/KitsuneKode/kittymux ~/kittymux && ~/kittymux/tools/try-trial.sh';
/** Look first, then install, in one line for people who are already sure. */
export const INSTALL_CMD = 'git clone https://github.com/KitsuneKode/kittymux ~/kittymux && ~/kittymux/install.sh';

const ROWS = [
  { title: 'Try it without installing', cmd: TRY_CMD, note: 'A kitty of its own, with its own config and state. Your kitty config and your running kitties are never touched, and the trial folder is removed when you close the window.' },
  { title: 'Install', cmd: '~/kittymux/install.sh', note: 'Checks its dependencies, backs up kitty.conf and adds a few include lines. Links kirx (and kittymux, the same command). It never overwrites a key of yours.' },
  { title: 'Get the look', cmd: 'kirx settings preset rex', note: 'The pixel sidebar, the card beside it, the cursor trail and split focus, as in the pictures. Split focus needs the shader-slang package.' },
  { title: 'Check', cmd: 'kirx doctor', note: 'Lists anything that is off, and how to fix it.' },
] as const;

/** A list of rows, not a set of cards: the commands are the content, so each row is a name and a note on the left and the command, ready to copy, on the right. */
export function Install() {
  return (
    <section id="try" aria-labelledby="install-title" className="mx-auto w-full max-w-[1280px] scroll-mt-6 px-5 py-16 md:px-8 lg:py-24">
      <h2 id="install-title" className="t-h2 max-w-[20ch]">Try it, then install it</h2>
      <p className="t-lead mt-4 max-w-[52ch] text-mute">Thirty seconds each. Linux, kitty 0.48 or newer, with jq, python3, fzf and git.</p>
      <ol className="mt-12 flex flex-col gap-10">
        {ROWS.map((r) => (
          <li key={r.title} className="grid gap-4 lg:grid-cols-12 lg:gap-10">
            <div className="lg:col-span-4">
              <h3 className="t-h3">{r.title}</h3>
              <p className="t-small mt-2 max-w-[40ch] text-mute">{r.note}</p>
            </div>
            <div className="flex min-w-0 flex-col items-start gap-3 lg:col-span-8">
              <pre className="t-mono w-full whitespace-pre-wrap rounded-xl bg-[var(--code-bg)] p-4 text-[var(--code-fg)] [overflow-wrap:anywhere]"><code>{r.cmd}</code></pre>
              <CopyButton text={r.cmd} label="Copy command" context={r.title} className="raised" />
            </div>
          </li>
        ))}
      </ol>
    </section>
  );
}
