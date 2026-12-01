import { useEffect, useState } from 'react';
import { cn } from '@/lib/cn';

type Mark = 'claude' | 'openai' | 'opencode' | 'googlegemini' | 'shell';
type SideTab = 'agents' | 'usage' | 'inbox';
type Tone = 'waiting' | 'working' | 'done' | 'idle';

type Line = readonly [string, string];
type AgentRow = readonly [
  id: string,
  mark: Mark,
  title: string,
  sub: string,
  tone: Tone,
  group: 'Needs you' | 'Working' | 'Finished' | 'Idle',
  meta: string,
  badge: string,
  stateLabel: string,
  lines: readonly Line[],
  ask?: readonly [string, string, string],
];

const AGENTS: readonly AgentRow[] = [
  [
    'claude', 'claude', 'migrate auth', 'Needs you · 4m', 'waiting', 'Needs you', 'api · feat/sessions', '1', 'Needs you',
    [
      ['ws-dim', '⏺ Read src/auth/session.ts'],
      ['ws-dim', '⏺ Update db/migrations/0042_sessions.sql'],
      ['ws-add', '+ create table sessions ('],
      ['ws-add', '+   id uuid primary key,'],
      ['ws-add', '+   user_id uuid not null,'],
      ['ws-add', '+   expires_at timestamptz not null'],
      ['ws-add', '+ );'],
      ['ws-del', '- drop table legacy_tokens;'],
      ['ws-dim', '⏺ Bash bun run db:migrate --env prod'],
    ],
    ['Run the migration against prod?', '❯ 1. Yes', '2. No, and tell Claude what to do'],
  ],
  [
    'gemini', 'googlegemini', 'licence audit', 'Limit · resets in 42m', 'waiting', 'Needs you', 'web · chore/spdx', '2', 'Limited',
    [
      ['ws-dim', '▸ Scanning 184 packages in bun.lock'],
      ['ws-ok', '✓ 181 MIT / Apache-2.0 / ISC verified'],
      ['ws-warn', '⊘ Quota reached for Gemini 2.5 Pro'],
      ['ws-dim', '  Window resets in 42m (16:40 local)'],
      ['', '  State saved to .audit-progress.json'],
    ],
  ],
  [
    'codex', 'openai', 'port the bar', 'Working · 12m', 'working', 'Working', 'kirx · feat/glass-rail', '3', 'Working',
    [
      ['ws-dim', '▸ Editing python/kittymux_panel.py'],
      ['ws-add', '+ draw_rounded_ring(surface, rect, radius=12)'],
      ['ws-add', '+ dim_unfocused_panes(alpha=0.58)'],
      ['ws-dim', '▸ Running python3 -m unittest tests.test_panel'],
      ['ws-ok', '  42 tests passing · watching layout diff…'],
    ],
  ],
  [
    'opencode', 'opencode', 'release notes', 'Finished', 'done', 'Finished', 'docs · main', '4', 'Finished',
    [
      ['ws-dim', '▸ Summarised 14 commits since v0.9.4'],
      ['ws-add', '+ Updated CHANGELOG.md under [Unreleased]'],
      ['ws-ok', '✓ python3 -m unittest tests.test_docs (ok)'],
      ['ws-ok', '✓ Ready for review — waiting on you'],
    ],
  ],
  [
    'shell', 'shell', 'shell', '~/code/api', 'idle', 'Idle', 'api · feat/sessions', '5', '',
    [
      ['', '$ kirx sessions ls'],
      ['ws-ok', '* quiet-harbor   5 tabs  (1 needs you)'],
      ['ws-dim', '  amber-ridge    3 tabs  (parked)'],
      ['ws-dim', '  misty-cove     1 tab   (parked)'],
    ],
  ],
];

const USAGE = [
  ['Codex', 'plus', [['5h · 3h 49m', 99, 34, 'var(--st-waiting)'], ['wk · 4d 18h', 63, 42, 'var(--st-done)']]],
  ['Claude', 'max', [['5h · 2h 12m', 44, 56, 'var(--st-working)'], ['wk · 3d 06h', 29, 48, 'var(--st-done)']]],
] as const;

const GROUPS = ['Needs you', 'Working', 'Finished', 'Idle'] as const;
const TABS = [['agents', 'Agents'], ['usage', 'Usage'], ['inbox', 'Inbox']] as const;

function AgentMark({ mark, className }: { mark: Mark; className?: string }) {
  if (mark === 'shell') return <span className={cn('ws-mark ws-mark-shell', className)} aria-hidden="true">&gt;_</span>;
  return (
    <span className={cn('ws-mark', className)} aria-hidden="true">
      <i style={{ maskImage: `url(/brand/marks/${mark}.svg)`, WebkitMaskImage: `url(/brand/marks/${mark}.svg)` }} />
    </span>
  );
}

/** Interactive Stageshow preview of kirX (pixel sidebar, Rex-style panes, command palette, pane numbers, Usage, Inbox). */
export function Workspace({ className }: { className?: string }) {
  const [sideTab, setSideTab] = useState<SideTab>('agents');
  const [selectedId, setSelectedId] = useState('claude');
  const [paletteOpen, setPaletteOpen] = useState(false);
  const [showNumbers, setShowNumbers] = useState(false);
  const [splitFocus, setSplitFocus] = useState(true);
  const [dismissed, setDismissed] = useState(false);

  const active = AGENTS.find((a) => a[0] === selectedId) ?? AGENTS[0];
  const tabIndex = sideTab === 'agents' ? 0 : sideTab === 'usage' ? 1 : 2;

  useEffect(() => {
    if (!paletteOpen) return;
    const onKey = (e: KeyboardEvent) => { if (e.key === 'Escape') setPaletteOpen(false); };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, [paletteOpen]);

  const jumpTo = (id: string) => {
    setSelectedId(id);
    setSideTab('agents');
    setPaletteOpen(false);
    setShowNumbers(false);
  };

  return (
    <div role="region" aria-label="Interactive kirX workspace preview on made-up data" className={cn('ws', className)}>
      <div className="ws-shell">
        <div className="ws-beam-track" aria-hidden="true"><div className="ws-beam" /></div>
        <div className="ws-win">
          <div className="ws-toolbar">
            <div className="ws-toolbar-group">
              <span className="font-mono text-[11.5px] text-[var(--stage-muted)]">kitty · quiet-harbor</span>
              <span className="hidden text-[11.5px] text-[var(--stage-muted)] sm:inline">Click any tab or toggle a view</span>
            </div>
            <div className="ws-toolbar-group">
              <button type="button" className="ws-mode-btn" aria-pressed={paletteOpen} onClick={() => { setPaletteOpen((v) => !v); setShowNumbers(false); }}>
                <span>Command palette</span>
                <span className="ws-key hidden sm:inline">ctrl+alt+shift+space</span>
              </button>
              <button type="button" className="ws-mode-btn" aria-pressed={showNumbers} onClick={() => { setShowNumbers((v) => !v); setPaletteOpen(false); }}>
                <span>Pane numbers</span>
                <span className="ws-key hidden md:inline">ctrl+alt+e</span>
              </button>
              <button type="button" className="ws-mode-btn ws-hide-xs" aria-pressed={splitFocus} onClick={() => setSplitFocus((v) => !v)}>
                Split focus
              </button>
            </div>
          </div>

          <div className="ws-body">
            <div className="ws-side">
              <div className="ws-pills" role="tablist" aria-label="Sidebar views">
                <span aria-hidden="true" className="ws-pill-thumb" style={{ transform: `translateX(${tabIndex * 100}%)` }} />
                {TABS.map(([id, label]) => (
                  <button key={id} type="button" role="tab" aria-selected={sideTab === id} className="ws-pill" onClick={() => setSideTab(id)}>{label}</button>
                ))}
              </div>

              <div className="ws-head">
                <img src="/brand/mascot-avatar-64.png" width={32} height={32} alt="" className="ws-avatar" />
                <span className="min-w-0 flex-1">
                  <span className="ws-head-title">quiet-harbor</span>
                  <span className="ws-head-sub">5 tabs</span>
                </span>
                <span className="ws-chip">2 need you</span>
              </div>

              {sideTab === 'agents' && (
                <div key="agents" className="view-swap flex flex-col gap-1">
                  {GROUPS.map((g) => {
                    const rows = AGENTS.filter((a) => a[5] === g);
                    return (
                      <div key={g} className={cn('ws-group', g === 'Idle' && 'ws-group-idle')} data-tone={rows[0][4]}>
                        <div className="ws-group-head">
                          <span>{g}</span>
                          <span className="ws-count">{g === 'Idle' ? '' : rows.length}</span>
                        </div>
                        {rows.map(([id, mark, title, sub, tone, , , badge]) => (
                          <button key={id} type="button" className={cn('ws-row', selectedId === id && 'ws-row-on')} data-tone={tone} aria-pressed={selectedId === id} onClick={() => jumpTo(id)}>
                            <AgentMark mark={mark} className={tone === 'done' ? 'ws-mark-done' : undefined} />
                            <span className="min-w-0 flex-1">
                              <span className="ws-row-title">{title}</span>
                              <span className="ws-row-sub">{tone === 'working' ? <span className="ws-spin" aria-hidden="true" /> : null}{sub}</span>
                            </span>
                            <span className="ws-row-badge">{badge}</span>
                          </button>
                        ))}
                      </div>
                    );
                  })}
                </div>
              )}

              {sideTab === 'usage' && (
                <div key="usage" className="view-swap flex flex-col gap-3 pt-1">
                  {USAGE.map(([name, plan, windows]) => (
                    <div key={name} className="ws-gauge-card">
                      <div className="flex items-center justify-between gap-2">
                        <span className="font-semibold text-[var(--stage-fg)]">{name}</span>
                        <span className="rounded-full bg-white/8 px-2 py-0.5 font-mono text-[11px] text-[var(--stage-muted)]">{plan}</span>
                      </div>
                      {windows.map(([label, pct, pace, color]) => (
                        <div key={label} className="mt-2.5">
                          <div className="mb-1 flex items-center justify-between text-[11.5px]">
                            <span className="font-mono text-[var(--stage-muted)]">{label}</span>
                            <span className="font-mono font-semibold tabular-nums" style={{ color }}>{pct}%</span>
                          </div>
                          <div className="ws-gauge-track">
                            <div className="ws-gauge-fill" style={{ width: `${pct}%`, background: color }} />
                            <span className="ws-gauge-pace" style={{ left: `${pace}%` }} aria-hidden="true" />
                          </div>
                        </div>
                      ))}
                    </div>
                  ))}
                  <p className="px-1 text-[11.5px] text-[var(--stage-muted)]">Real local counters; live quotas are opt-in.</p>
                </div>
              )}

              {sideTab === 'inbox' && (
                <div key="inbox" className="view-swap flex flex-col gap-2.5 pt-1">
                  {!dismissed ? (
                    <div className="ws-gauge-card">
                      <div className="flex items-center justify-between gap-2 text-[11.5px] text-[var(--stage-muted)]">
                        <span>Claude · api</span><span className="tabular-nums">4m ago</span>
                      </div>
                      <p className="mt-1 font-semibold text-[var(--stage-fg)]">Run the migration against prod?</p>
                      <div className="mt-2.5 flex gap-2">
                        <button type="button" className="note-btn note-btn-on" onClick={() => jumpTo('claude')}>Jump</button>
                        <button type="button" className="note-btn" onClick={() => setDismissed(true)}>Dismiss</button>
                      </div>
                    </div>
                  ) : (
                    <div className="ws-gauge-card text-[12px] text-[var(--stage-muted)]">
                      <p>Dismissed locally. Nothing typed into Claude.</p>
                      <button type="button" className="mt-2 text-[var(--link)] underline underline-offset-4" onClick={() => setDismissed(false)}>Restore item</button>
                    </div>
                  )}
                  <div className="ws-gauge-card">
                    <div className="flex items-center justify-between gap-2 text-[11.5px] text-[var(--stage-muted)]">
                      <span>OpenCode · docs</span><span className="text-[var(--st-done)]">Finished</span>
                    </div>
                    <p className="mt-1 font-semibold text-[var(--stage-fg)]">Updated CHANGELOG.md</p>
                    <div className="mt-2.5 flex gap-2">
                      <button type="button" className="note-btn" onClick={() => jumpTo('opencode')}>Open pane</button>
                    </div>
                  </div>
                </div>
              )}
            </div>

            <div className="ws-main">
              <div className="ws-pane ws-pane-on">
                <div className="ws-pane-head">
                  <AgentMark mark={active[1]} />
                  <span className="ws-pane-title">{active[2]}</span>
                  <span className="ws-pane-meta">{active[6]}</span>
                  {active[8] ? <span className="ws-state" data-tone={active[4]}>{active[8]}</span> : null}
                </div>
                <div key={active[0]} className="ws-term view-swap">
                  {active[9].map(([cls, text], i) => <p key={i} className={cls || undefined}>{text}</p>)}
                  {active[10] ? (
                    <div className="ws-ask">
                      <p className="ws-ask-q">{active[10][0]}</p>
                      <p className="ws-ask-opt ws-ask-on">{active[10][1]}</p>
                      <p className="ws-ask-opt">{active[10][2]}</p>
                    </div>
                  ) : (
                    <p className="mt-2">$ <span className="ws-caret" aria-hidden="true" /></p>
                  )}
                </div>
                {showNumbers && <div className="ws-pane-num pop-in" aria-hidden="true"><span className="ws-pane-digit">1</span></div>}
              </div>

              <div className={cn('ws-pane ws-pane-secondary', splitFocus && 'ws-pane-dim')}>
                <div className="ws-pane-head">
                  <AgentMark mark="shell" />
                  <span className="ws-pane-title">tests</span>
                  <span className="ws-pane-meta">web · main</span>
                </div>
                <div className="ws-term">
                  <p>$ bun test</p>
                  <p className="ws-bar" style={{ width: '74%' }} />
                  <p className="ws-bar" style={{ width: '58%' }} />
                  <p className="ws-bar" style={{ width: '82%' }} />
                  <p className="ws-bar" style={{ width: '48%' }} />
                  <p className="ws-bar" style={{ width: '66%' }} />
                  <p className="ws-ok mt-1">128 pass · 0 fail</p>
                  <p className="mt-2">$ git status --short</p>
                  <p className="ws-dim">M db/migrations/0042_sessions.sql</p>
                  <p className="ws-dim">M src/auth/session.ts</p>
                  <p className="mt-1">$ <span className="ws-caret" aria-hidden="true" /></p>
                </div>
                {showNumbers && <div className="ws-pane-num pop-in" aria-hidden="true"><span className="ws-pane-digit">2</span></div>}
              </div>

              {paletteOpen && (
                <div className="ws-palette-scrim" onClick={() => setPaletteOpen(false)}>
                  <div role="dialog" aria-label="Command palette preview" className="ws-palette pop-in" onClick={(e) => e.stopPropagation()}>
                    <div className="ws-search">
                      <span className="ws-search-q"><span className="ws-caret" aria-hidden="true" />Search tabs, agents, sessions…</span>
                      <button type="button" className="ws-key cursor-pointer" onClick={() => setPaletteOpen(false)}>esc</button>
                    </div>
                    <div className="ws-pal-group">Needs you</div>
                    <button type="button" className="ws-pal-row ws-pal-on" onClick={() => jumpTo('claude')}>
                      <AgentMark mark="claude" />
                      <span className="min-w-0 flex-1 truncate">Run the migration against prod?</span>
                      <span className="ws-pal-meta">api · 4m</span>
                      <span className="ws-key">⏎</span>
                    </button>
                    <div className="ws-pal-group">Tabs</div>
                    <button type="button" className="ws-pal-row" onClick={() => jumpTo('codex')}>
                      <AgentMark mark="openai" /><span className="min-w-0 flex-1 truncate">port the bar</span><span className="ws-pal-meta">kirx · working</span>
                    </button>
                    <button type="button" className="ws-pal-row" onClick={() => jumpTo('opencode')}>
                      <AgentMark mark="opencode" /><span className="min-w-0 flex-1 truncate">release notes</span><span className="ws-pal-meta">docs · finished</span>
                    </button>
                    <div className="ws-pal-group">Actions</div>
                    <button type="button" className="ws-pal-row" onClick={() => { setSideTab('usage'); setPaletteOpen(false); }}>
                      <span className="ws-mark ws-mark-plus" aria-hidden="true">◔</span>
                      <span className="min-w-0 flex-1 truncate">Open usage &amp; quota gauges</span>
                      <span className="ws-pal-meta">local</span>
                    </button>
                  </div>
                </div>
              )}
            </div>
          </div>
        </div>
      </div>
    </div>
  );
}
