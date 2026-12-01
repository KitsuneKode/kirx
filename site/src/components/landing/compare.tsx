import { IconCheck, IconMinus } from '@tabler/icons-react';
import { DocLink } from '../doc-link';

type Cell = true | false | string;
/** Honest, and checked against each project's own docs (2026-12-01). Rex: a macOS app in public beta; on Linux, its server only. A cell that a project's docs do not settle says so. */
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

function Value({ v }: { v: Cell }) {
  if (v === true) return <><IconCheck aria-hidden="true" className="size-5 text-[color-mix(in_oklch,var(--fg)_80%,transparent)]" stroke={2} /><span className="sr-only">yes</span></>;
  if (v === false) return <><IconMinus aria-hidden="true" className="size-5 text-mute" stroke={1.75} /><span className="sr-only">no</span></>;
  return <span>{v}</span>;
}

const GAPS = [
  ['No server-owned persistence', 'kitty owns your processes. Close kitty and they end; a saved or autosaved session brings back the layout and each agent’s conversation, not the running programs.'],
  ['No floating panes', 'Panes tile. There is no pane that floats over the others yet.'],
  ['No remote hosts', 'kirX works on the machine in front of you. For a remote box, run ssh or tmux in a tab; tmux’s own keys pass through while it has focus.'],
  ['Linux only', 'Agent detection reads /proc. macOS and Windows are not supported, and kitty has no Windows build.'],
] as const;

/** A table, because this is a comparison; then the gaps as plain sentences beside a short claim. */
export function Compare() {
  return (
    <section aria-labelledby="compare" className="border-y border-line bg-card py-16 lg:py-24">
      <div className="mx-auto w-full max-w-[1280px] px-5 md:px-8">
        <h2 id="compare" className="t-h2 max-w-[22ch]">How it compares, honestly</h2>
        <p className="t-lead mt-4 max-w-[60ch] text-mute">Rex shows what an agent-aware terminal can be, and on Linux it ships only its server. tmux and zellij own your shells but know nothing about agents. kirX is the part you can use on Linux today.</p>
        <div tabIndex={0} role="region" aria-label="Comparison table, scrolls sideways on a narrow screen" className="tactile relative mt-10 overflow-x-auto rounded-2xl">
          <table className="w-full min-w-[46rem] border-collapse text-start text-[0.9375rem]">
            <thead className="bg-card-hi">
              <tr>
                <td className="sticky start-0 z-10 w-[28%] bg-card-hi px-4 py-3" />
                {COLS.map((c, i) => (
                  <th key={c} scope="col" className={i === 0 ? 'px-4 py-3 text-start font-mono font-extrabold tracking-[-0.02em] text-link' : 'px-4 py-3 text-start font-semibold'}>{c}</th>
                ))}
              </tr>
            </thead>
            <tbody>
              {ROWS.map(([label, ...cells]) => (
                <tr key={label} className="border-t border-line">
                  <th scope="row" className="sticky start-0 z-10 bg-[var(--card-fill)] px-4 py-3 text-start font-medium max-md:min-w-[9.5rem]">{label}</th>
                  {cells.map((v, i) => (
                    <td key={COLS[i]} className={i === 0 ? 'bg-[color-mix(in_oklch,var(--pink)_6%,transparent)] px-4 py-3 font-medium' : 'px-4 py-3 text-mute'}><Value v={v} /></td>
                  ))}
                </tr>
              ))}
            </tbody>
          </table>
        </div>
        <p className="t-caption mt-3 text-mute md:hidden">Swipe the table sideways for tmux, zellij and Rex.</p>
        <p className="t-caption mt-3 text-mute">Rex’s column comes from its own documentation: a macOS app in public beta, a Windows app for enrolled testers, and on Linux and FreeBSD the server only.</p>

        <div className="mt-20 grid gap-10 lg:grid-cols-12">
          <div className="lg:col-span-5">
            <h2 className="t-h2">What is not Rex yet</h2>
            <p className="t-body mt-4 max-w-[40ch] text-mute">kirX takes its cues from Rex. Here is what it does not do, so you can decide before you install.</p>
            <p className="t-body mt-6 text-mute">
              Moving over? <DocLink slug="users/coming-from-tmux-zellij-or-rex" className="font-semibold text-link underline underline-offset-4">What maps to what from tmux, zellij and Rex</DocLink>.
            </p>
          </div>
          <dl className="flex flex-col gap-7 lg:col-span-6 lg:col-start-7">
            {GAPS.map(([t, d]) => (
              <div key={t}>
                <dt className="t-h3">{t}</dt>
                <dd className="t-body mt-2 text-mute">{d}</dd>
              </div>
            ))}
          </dl>
        </div>
      </div>
    </section>
  );
}
