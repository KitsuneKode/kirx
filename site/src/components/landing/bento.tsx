import { useState } from 'react';
import { Shot } from '../terminal-window';
import { cn } from '@/lib/cn';

function onTileMove(e: React.PointerEvent<HTMLElement>) {
  if (e.pointerType !== 'mouse') return;
  const r = e.currentTarget.getBoundingClientRect();
  e.currentTarget.style.setProperty('--mx', `${e.clientX - r.left}px`);
  e.currentTarget.style.setProperty('--my', `${e.clientY - r.top}px`);
}

function Tile({ title, text, className, fill = false, children }: { title: string; text: string; className?: string; fill?: boolean; children: React.ReactNode }) {
  return (
    <article
      onPointerMove={onTileMove}
      className={cn('tile group relative flex flex-col overflow-clip rounded-[24px]', className)}
    >
      <div className="relative z-10 p-6 sm:p-7">
        <h3 className="t-h3">{title}</h3>
        <p className="t-small mt-1.5 max-w-[44ch] text-mute">{text}</p>
      </div>
      <div className={fill ? 'relative min-h-0 flex-1' : 'relative mt-auto'}>{children}</div>
    </article>
  );
}

function Frame({ children, className }: { children: React.ReactNode; className?: string }) {
  return <div className={cn('tile-frame overflow-clip rounded-t-2xl bg-[var(--code-bg)]', className)}>{children}</div>;
}

const SESSIONS = [
  { name: 'quiet-harbor', tabs: '5 tabs', state: 'active', note: 'api · kirx · docs (1 needs you)' },
  { name: 'amber-ridge', tabs: '3 tabs', state: 'parked', note: 'billing · worker (processes alive)' },
  { name: 'misty-cove', tabs: '1 tab', state: 'parked', note: 'dotfiles · main' },
] as const;

export function Bento() {
  const [activeSession, setActiveSession] = useState<string>('quiet-harbor');
  const [notifState, setNotifState] = useState<'idle' | 'jumped' | 'dismissed'>('idle');
  const currentSession = SESSIONS.find((s) => s.name === activeSession) ?? SESSIONS[0];

  return (
    <section aria-labelledby="bento" className="mx-auto w-full max-w-[1220px] px-5 py-16 md:px-8 lg:py-24">
      <div className="flex flex-col justify-between gap-4 lg:flex-row lg:items-end">
        <h2 id="bento" className="t-h2 max-w-[22ch]">Nine agents. One glance says which one is waiting.</h2>
        <p className="t-body max-w-[46ch] text-mute">Every surface reads the same state from the same screen: the sidebar, pane headers, command palette, inbox and desktop alerts never disagree.</p>
      </div>

      <div className="mt-10 grid gap-4 lg:grid-cols-12 lg:grid-rows-[auto_auto_auto]">
        {/* Tall lead tile: Sidebar */}
        <Tile
          title="A sidebar that knows who needs you"
          text="Every tab is a row: agent icon, task, folder, branch and one verified state. Waiting agents carry a stripe and their exact question."
          className="lg:col-span-5 lg:row-span-2"
          fill
        >
          <div className="relative z-10 mx-6 mb-4 flex flex-wrap gap-2 sm:mx-7">
            <span className="inline-flex items-center gap-1.5 rounded-full bg-card-hi px-2.5 py-1 text-xs font-medium text-ink">◐ working</span>
            <span className="inline-flex items-center gap-1.5 rounded-full bg-card-hi px-2.5 py-1 text-xs font-medium text-ink">! needs you</span>
            <span className="inline-flex items-center gap-1.5 rounded-full bg-card-hi px-2.5 py-1 text-xs font-medium text-ink">⊘ limited</span>
            <span className="inline-flex items-center gap-1.5 rounded-full bg-card-hi px-2.5 py-1 text-xs font-medium text-ink">✓ done</span>
          </div>
          <Frame className="mx-6 max-h-[430px] sm:mx-7 lg:absolute lg:inset-x-0 lg:top-10 lg:bottom-0 lg:max-h-none">
            <Shot name="bar" alt="The kirX vertical bar with nine made-up tabs: one asks 'Do you want to proceed?' and carries a stripe, another is working." />
          </Frame>
        </Tile>

        {/* Numbered panes — always framed in dark terminal chrome so the high-contrast pane numbers read razor-sharp in both themes */}
        <Tile
          title="Focus and number panes"
          text="Rounded highlight on the focused pane, draggable pane title bars, split focus dimming, and instant numbers on ctrl+alt+e to jump or swap by digit."
          className="lg:col-span-7"
        >
          <Frame className="ms-6 rounded-e-none bg-[#181926] sm:ms-7">
            <img
              src="/assets/shots/panes-numbers-dark.png"
              width={960}
              height={540}
              loading="lazy"
              decoding="async"
              alt="Four terminal panes with large numbers 2, 3 and 4 overlaid on them to focus or swap a pane by pressing its digit."
              className="h-auto w-full"
            />
          </Frame>
        </Tile>

        {/* Usage gauges */}
        <Tile
          title="Usage, without guessing"
          text="Provider limits as gauges with a pace notch and reset countdown. Real local numbers or unavailable."
          className="lg:col-span-4"
        >
          <Frame className="mx-6 max-h-[280px] sm:mx-7">
            <Shot name="panel-usage" alt="The usage view: provider tiles, and a card with a five-hour and a weekly limit, each with a gauge and the time to reset." />
          </Frame>
        </Tile>

        {/* Interactive Sessions mini-switcher */}
        <Tile
          title="Sessions with names"
          text="New session gives a fresh name. Switching parks a session with its processes alive."
          className="lg:col-span-3"
        >
          <div className="mx-6 mb-6 flex flex-col gap-2 sm:mx-7 sm:mb-7">
            {SESSIONS.map((s) => {
              const on = s.name === activeSession;
              return (
                <button
                  key={s.name}
                  type="button"
                  data-press=""
                  aria-pressed={on}
                  onClick={() => setActiveSession(s.name)}
                  className={cn(
                    'flex items-center justify-between gap-2 rounded-xl px-3 py-2.5 text-start transition-colors duration-150',
                    on
                      ? 'raised font-semibold text-ink ring-1 ring-pink/45'
                      : 'bg-card-hi text-mute hover:text-ink',
                  )}
                >
                  <span className="t-mono truncate text-[0.8125rem]">{s.name}</span>
                  <span className="t-caption shrink-0 tabular-nums text-mute">{s.tabs}</span>
                </button>
              );
            })}
            <div key={currentSession.name} className="view-swap mt-1 rounded-xl bg-[var(--code-bg)] px-3 py-2.5 text-[var(--code-fg)]">
              <div className="flex items-center justify-between gap-2 text-[11px] text-[var(--stage-muted)]">
                <span className="font-mono">$ kirx sessions switch {currentSession.name}</span>
              </div>
              <p className="mt-1 text-xs text-[var(--stage-fg)]">{currentSession.note}</p>
            </div>
          </div>
        </Tile>

        {/* Full-width interactive Notifications tile */}
        <article
          onPointerMove={onTileMove}
          className="tile relative grid overflow-clip rounded-[24px] lg:col-span-12 lg:grid-cols-12"
        >
          <div className="p-6 sm:p-8 lg:col-span-5 lg:py-11">
            <h3 className="t-h3">Told when it matters, never moved</h3>
            <p className="t-small mt-2 max-w-[44ch] text-mute">
              A desktop notification when an agent you are not looking at starts waiting, an inbox for every question and finished run, and <kbd className="kbd-cap text-xs">ctrl+alt+y</kbd> to jump to whoever waited longest. Focus moves only when you ask; nothing ever types into an agent for you.
            </p>
          </div>
          <div className="night relative flex min-h-[260px] items-center justify-center px-6 py-10 lg:col-span-7 lg:rounded-s-[22px]">
            <div className="relative w-full max-w-[400px]">
              <div className="note note-back" aria-hidden="true">
                <span className="note-app">kirX</span>
                <p className="note-title">Codex finished in kirx</p>
                <p className="note-body">port the bar</p>
              </div>
              {notifState === 'idle' ? (
                <div key="idle" className="note view-swap">
                  <span className="note-app">kirX · now</span>
                  <p className="note-title">Claude needs you in api</p>
                  <p className="note-body">Run the migration against prod?</p>
                  <div className="note-actions">
                    <button type="button" className="note-btn note-btn-on" onClick={() => setNotifState('jumped')}>Jump</button>
                    <button type="button" className="note-btn" onClick={() => setNotifState('dismissed')}>Dismiss</button>
                  </div>
                </div>
              ) : (
                <div key={notifState} className="note view-swap">
                  <span className="note-app">kirX · handled</span>
                  <p className="note-title">
                    {notifState === 'jumped' ? 'Focused api · migrate auth' : 'Card dismissed'}
                  </p>
                  <p className="mt-1 text-xs text-[var(--stage-muted)]">
                    {notifState === 'jumped'
                      ? 'Switched to the waiting pane. Nothing was typed into Claude.'
                      : 'Hidden from desktop; still waiting safely in your inbox.'}
                  </p>
                  <div className="note-actions">
                    <button type="button" className="note-btn" onClick={() => setNotifState('idle')}>Replay notification</button>
                  </div>
                </div>
              )}
            </div>
          </div>
        </article>
      </div>
    </section>
  );
}
