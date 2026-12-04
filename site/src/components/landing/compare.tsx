import { IconArrowRight, IconCheck, IconMinus } from '@tabler/icons-react';
import { DocLink } from '../doc-link';

type Cell = true | false | string;
/** Honest, checked against each project's own docs (2026-12-01). Rex: macOS app in public beta; on Linux, server only. */
const ROWS: [string, Cell, Cell, Cell, Cell][] = [
  ['A window to work in on Linux', 'kitty', 'inside any terminal', 'inside any terminal', 'no client yet'],
  ['Knows which AI agent needs you', true, false, false, 'in the macOS app'],
  ['Command palette', true, false, false, true],
  ['Sessions with generated names', true, false, true, 'agents name them'],
  ['Shells outlive the terminal', 'save and restore', true, true, true],
  ['Floating panes', false, 'popups', true, 'not in its docs'],
  ['Remote hosts', 'ssh or tmux in a tab', true, true, 'remote servers'],
  ['GPU rendering, images, ligatures', 'kitty’s own', 'your terminal’s', 'your terminal’s', 'its own app'],
  ['Licence', 'MIT', 'ISC', 'MIT', 'beta for testers'],
];
const COLS = ['kirX', 'tmux', 'zellij', 'Rex on Linux'] as const;

function Value({ v, highlight = false }: { v: Cell; highlight?: boolean }) {
  if (v === true) {
    return (
      <>
        <span className={highlight ? 'inline-flex size-6 items-center justify-center rounded-full bg-pink/15 text-link' : 'inline-flex size-6 items-center justify-center text-ink/80'}>
          <IconCheck aria-hidden="true" className="size-4" stroke={2.25} />
        </span>
        <span className="sr-only">yes</span>
      </>
    );
  }
  if (v === false) return <><IconMinus aria-hidden="true" className="size-4 text-mute" stroke={1.75} /><span className="sr-only">no</span></>;
  return <span>{v}</span>;
}

const GAPS = [
  ['No server-owned persistence', 'kitty owns your processes. Close kitty and they end; a saved or autosaved session brings back the layout and each agent’s conversation, not the running programs.'],
  ['No floating panes', 'Panes tile. There is no pane that floats over the others yet.'],
  ['No remote hosts', 'kirX works on the machine in front of you. For a remote box, run ssh or tmux in a tab; tmux’s own keys pass through while it has focus.'],
  ['Linux only', 'Agent detection reads /proc. macOS and Windows are not supported, and kitty has no Windows build.'],
] as const;

export function Compare() {
  return (
    <section aria-labelledby="compare" className="border-y border-line bg-card py-16 lg:py-22">
      <div className="mx-auto w-full max-w-[1220px] px-5 md:px-8">
        <div className="flex flex-col justify-between gap-4 lg:flex-row lg:items-end">
          <h2 id="compare" className="t-h2 max-w-[20ch]">How it compares, honestly</h2>
          <p className="t-body max-w-[52ch] text-mute">Rex shows what an agent-aware terminal can be, and on Linux it ships only its server. tmux and zellij own your shells but know nothing about agents. kirX is what you can run on Linux today.</p>
        </div>

        <div tabIndex={0} role="region" aria-label="Comparison table, scrolls sideways on a narrow screen" className="tactile relative mt-9 overflow-x-auto rounded-2xl">
          <table className="w-full min-w-[46rem] border-collapse text-start text-[0.9375rem]">
            <thead className="bg-card-hi">
              <tr>
                <td className="sticky start-0 z-10 w-[28%] bg-card-hi px-4 py-3.5" />
                {COLS.map((c, i) => (
                  <th
                    key={c}
                    scope="col"
                    className={
                      i === 0
                        ? 'border-t-2 border-t-pink bg-[color-mix(in_oklch,var(--pink)_7%,var(--surface-hi))] px-4 py-3.5 text-start font-mono font-extrabold tracking-[-0.02em] text-link'
                        : 'px-4 py-3.5 text-start font-semibold text-ink'
                    }
                  >
                    {c}
                  </th>
                ))}
              </tr>
            </thead>
            <tbody>
              {ROWS.map(([label, ...cells]) => (
                <tr key={label} className="border-t border-line">
                  <th scope="row" className="sticky start-0 z-10 bg-[var(--card-fill)] px-4 py-3 text-start font-medium max-md:min-w-[9.5rem]">{label}</th>
                  {cells.map((v, i) => (
                    <td key={COLS[i]} className={i === 0 ? 'bg-[color-mix(in_oklch,var(--pink)_5%,transparent)] px-4 py-3 font-medium text-ink' : 'px-4 py-3 text-mute'}>
                      <Value v={v} highlight={i === 0} />
                    </td>
                  ))}
                </tr>
              ))}
            </tbody>
          </table>
        </div>
        <p className="t-caption mt-3 text-mute md:hidden">Swipe the table sideways for tmux, zellij and Rex.</p>
        <p className="t-caption mt-3 text-mute">Rex’s column comes from its own documentation: a macOS app in public beta, a Windows app for enrolled testers, and on Linux and FreeBSD the server only.</p>

        <div className="mt-16 grid gap-8 border-t border-line pt-14 lg:grid-cols-12">
          <div className="flex flex-col justify-between gap-6 lg:col-span-4">
            <div>
              <h2 className="t-h2">What is not Rex yet</h2>
              <p className="t-body mt-3 max-w-[38ch] text-mute">kirX takes its cues from Rex. Here is what it does not do yet, so you can decide before installing.</p>
            </div>
            <DocLink
              slug="users/coming-from-tmux-zellij-or-rex"
              data-press=""
              className="raised group inline-flex min-h-11 w-fit items-center gap-2 rounded-full px-4 text-sm font-semibold text-ink"
            >
              <span>tmux, zellij &amp; Rex migration guide</span>
              <IconArrowRight aria-hidden="true" className="size-4 text-link motion-safe:transition-transform motion-safe:duration-150 group-hover:translate-x-0.5" stroke={2} />
            </DocLink>
          </div>
          <dl className="grid gap-4 sm:grid-cols-2 lg:col-span-8">
            {GAPS.map(([t, d]) => (
              <div key={t} className="rounded-2xl bg-page p-5 shadow-[inset_0_0_0_1px_var(--line)]">
                <dt className="t-h3 !text-[1.0625rem]">{t}</dt>
                <dd className="t-small mt-2 text-mute">{d}</dd>
              </div>
            ))}
          </dl>
        </div>
      </div>
    </section>
  );
}
