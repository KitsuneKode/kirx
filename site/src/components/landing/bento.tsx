import { Shot } from '../terminal-window';
import { cn } from '@/lib/cn';

/**
 * What you get, as one bento: tiles of different shapes, each one idea and the product showing it. Real screenshots from the rigs
 * (made-up data) wherever the product can be photographed; two small drawings (sessions, notifications) where a photograph would be a desktop.
 * Every picture runs off its tile's edge instead of floating in it with air on four sides.
 */
function Tile({ title, text, className, fill = false, children }: { title: string; text: string; className?: string; fill?: boolean; children: React.ReactNode }) {
  return (
    <article className={cn('tile group relative flex flex-col overflow-clip rounded-[28px]', className)}>
      <div className="relative z-10 p-6 sm:p-8">
        <h3 className="t-h3">{title}</h3>
        <p className="t-small mt-2 max-w-[44ch] text-mute">{text}</p>
      </div>
      <div className={fill ? 'relative min-h-0 flex-1' : 'relative mt-auto'}>{children}</div>
    </article>
  );
}

/** A screenshot in a dark frame that leaves the tile at its bottom (and, with `bleedEnd`, its right) edge. */
function Frame({ children, className }: { children: React.ReactNode; className?: string }) {
  return <div className={cn('tile-frame overflow-clip rounded-t-2xl bg-[var(--code-bg)]', className)}>{children}</div>;
}

const SESSIONS = [
  ['quiet-harbor', '5 tabs', true],
  ['amber-ridge', '3 tabs', false],
  ['misty-cove', '1 tab', false],
] as const;

export function Bento() {
  return (
    <section aria-labelledby="bento" className="mx-auto w-full max-w-[1280px] px-5 py-16 md:px-8 lg:py-24">
      <h2 id="bento" className="t-h2 max-w-[22ch]">Nine agents. One glance says which one is waiting.</h2>
      <p className="t-lead mt-4 max-w-[56ch] text-mute">Every view reads the same state from the same screen: the sidebar, the pane headers, the palette, the notifications and the panel never disagree.</p>

      <div className="mt-12 grid gap-4 lg:grid-cols-12 lg:grid-rows-[auto_auto_auto]">
        <Tile
          title="A sidebar that knows who needs you"
          text="Each row is a tab: the agent, its task, the folder and branch, and one state. The one that needs you carries a stripe and its question."
          className="lg:col-span-5 lg:row-span-2"
          fill
        >
          <Frame className="mx-6 max-h-[440px] sm:mx-8 lg:absolute lg:inset-x-0 lg:top-0 lg:bottom-0 lg:max-h-none">
            <Shot name="bar" alt="The kirX vertical bar with nine made-up tabs: one asks 'Do you want to proceed?' and carries a stripe, another is working." />
          </Frame>
        </Tile>

        <Tile
          title="Panes, the Rex way"
          text="A rounded highlight on the pane you are in, a header on every pane, and numbers on demand: ctrl+alt+e, then a digit to jump or swap."
          className="lg:col-span-7"
        >
          <Frame className="ms-6 sm:ms-8 rounded-e-none">
            <Shot name="panes-numbers" alt="Four panes with a large number drawn on each, to focus or swap one by pressing its digit." />
          </Frame>
        </Tile>

        <Tile
          title="Usage, without guessing"
          text="Each provider's limits as gauges with a pace notch and a reset countdown. Real local numbers or unavailable."
          className="lg:col-span-4"
        >
          <Frame className="mx-6 max-h-[300px] sm:mx-8">
            <Shot name="panel-usage" alt="The usage view: provider tiles, and a card with a five-hour and a weekly limit, each with a gauge and the time to reset." />
          </Frame>
        </Tile>

        <Tile title="Sessions with names" text="New session gives a fresh name. Switching parks a session with its processes alive." className="lg:col-span-3">
          <div className="mx-6 mb-6 flex flex-col gap-2 sm:mx-8 sm:mb-8" aria-label="Three sessions: quiet-harbor, the current one with five tabs, amber-ridge and misty-cove" role="img">
            {SESSIONS.map(([name, tabs, on]) => (
              <div key={name} aria-hidden="true" className={cn('flex items-center justify-between gap-3 rounded-xl px-3 py-2.5', on ? 'raised font-semibold' : 'bg-card-hi')}>
                <span className="t-mono flex min-w-0 items-center gap-2 text-[0.8125rem]"><span className={cn('size-1.5 shrink-0 rounded-full', on ? 'bg-pink' : 'bg-transparent')} />{name}</span>
                <span className="t-caption shrink-0 text-mute">{tabs}</span>
              </div>
            ))}
            <code aria-hidden="true" className="t-mono mt-2 w-fit rounded-md bg-[var(--code-bg)] px-2.5 py-1.5 text-[0.8125rem] text-[var(--code-fg)]">kirx sessions start</code>
          </div>
        </Tile>

        <article className="tile relative grid overflow-clip rounded-[28px] lg:col-span-12 lg:grid-cols-12">
          <div className="p-6 sm:p-8 lg:col-span-5 lg:py-12">
            <h3 className="t-h3">Told when it matters, never moved</h3>
            <p className="t-small mt-2 max-w-[44ch] text-mute">
              A desktop notification when an agent you are not looking at starts waiting, an inbox that keeps every question and finished run, and ctrl+alt+y to jump to whoever has waited longest. Focus moves only when you ask; nothing ever types into an agent for you.
            </p>
          </div>
          <div role="img" aria-label="Two desktop notifications on made-up data: Claude needs you in api, asking to run the migration against prod, with Jump and Dismiss; behind it, Codex finished port the bar." className="night min-h-[280px] lg:col-span-7 lg:rounded-s-[22px]">
              <div aria-hidden="true" className="absolute inset-x-6 top-14 sm:inset-x-auto sm:end-12 sm:w-[380px]">
                <div className="note note-back">
                  <span className="note-app">kirX</span>
                  <p className="note-title">Codex finished in kirx</p>
                  <p className="note-body">port the bar</p>
                </div>
                <div className="note">
                  <span className="note-app">kirX · now</span>
                  <p className="note-title">Claude needs you in api</p>
                  <p className="note-body">Run the migration against prod?</p>
                  <div className="note-actions"><span className="note-btn note-btn-on">Jump</span><span className="note-btn">Dismiss</span></div>
                </div>
              </div>
          </div>
        </article>
      </div>
    </section>
  );
}
