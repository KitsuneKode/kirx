import { cn } from '@/lib/cn';

/**
 * The hero's product shot: a kirX workspace drawn in HTML, after the real pixel panel (docs/screenshots/rex-adopt) and the `rex` preset.
 * One story: the palette is open over the panes, and the agent that needs you is the first thing it offers; the sidebar
 * says the same thing in its Needs you group, and the focused pane shows the question itself. Real words only on that story; the rest is quiet.
 * It is a picture (role="img" with one label): nothing in it is focusable, and screen readers hear the label, not forty fragments.
 * Motion: the palette rises once after load and the working spinner turns a quarter every 3 s, as in the product. None of it under reduced motion.
 */
type Mark = 'claude' | 'openai' | 'opencode' | 'googlegemini' | 'shell';

function AgentMark({ mark, className }: { mark: Mark; className?: string }) {
  if (mark === 'shell') return <span className={cn('ws-mark ws-mark-shell', className)}>&gt;_</span>;
  return <span className={cn('ws-mark', className)}><i style={{ maskImage: `url(/brand/marks/${mark}.svg)`, WebkitMaskImage: `url(/brand/marks/${mark}.svg)` }} /></span>;
}

function Row({ mark, title, sub, tone, selected, badge }: { mark: Mark; title: string; sub: string; tone: 'waiting' | 'working' | 'done' | 'idle'; selected?: boolean; badge?: string }) {
  return (
    <div className={cn('ws-row', selected && 'ws-row-on')} data-tone={tone}>
      <AgentMark mark={mark} className={tone === 'done' ? 'ws-mark-done' : undefined} />
      <span className="min-w-0 flex-1">
        <span className="ws-row-title">{title}</span>
        <span className="ws-row-sub">{tone === 'working' ? <span className="ws-spin" /> : null}{sub}</span>
      </span>
      {badge ? <span className="ws-row-badge">{badge}</span> : null}
    </div>
  );
}

function Group({ name, count, tone, children }: { name: string; count: string; tone: 'waiting' | 'working' | 'done' | 'idle'; children: React.ReactNode }) {
  return (
    <div className="ws-group" data-tone={tone}>
      <div className="ws-group-head"><span>{name}</span><span className="ws-count">{count}</span></div>
      {children}
    </div>
  );
}

export function Workspace({ className }: { className?: string }) {
  return (
    <div
      role="img"
      aria-label="A kirX workspace on made-up data: the sidebar groups five tabs by state, with one agent under Needs you; the command palette is open over two panes and offers that agent first; the focused pane, ringed, shows its question: run the migration against prod?"
      className={cn('ws', className)}
    >
      <div className="ws-win" aria-hidden="true">
        <aside className="ws-side">
          <div className="ws-pills">
            <span className="ws-pill ws-pill-on">Agents</span>
            <span className="ws-pill">Usage</span>
            <span className="ws-pill">Inbox</span>
          </div>
          <div className="ws-head">
            <img src="/brand/mascot-avatar-64.png" width={32} height={32} alt="" className="ws-avatar" />
            <span className="min-w-0 flex-1">
              <span className="ws-head-title">quiet-harbor</span>
              <span className="ws-head-sub">5 tabs</span>
            </span>
            <span className="ws-chip">1 needs you</span>
          </div>
          <Group name="Needs you" count="2" tone="waiting">
            <Row mark="claude" title="migrate auth" sub="Needs you · 4m" tone="waiting" selected badge="2" />
            <Row mark="googlegemini" title="licence audit" sub="Limit · resets in 42m" tone="waiting" />
          </Group>
          <Group name="Working" count="1" tone="working">
            <Row mark="openai" title="port the bar" sub="Working · 12m" tone="working" />
          </Group>
          <Group name="Finished" count="1" tone="done">
            <Row mark="opencode" title="release notes" sub="Finished" tone="done" />
          </Group>
          <Group name="Idle" count="" tone="idle">
            <Row mark="shell" title="shell" sub="~/code/api" tone="idle" />
          </Group>
        </aside>

        <div className="ws-main">
          <section className="ws-pane ws-pane-on">
            <header className="ws-pane-head">
              <AgentMark mark="claude" />
              <span className="ws-pane-title">migrate auth</span>
              <span className="ws-pane-meta">api · feat/sessions</span>
              <span className="ws-state" data-tone="waiting">Needs you</span>
            </header>
            <div className="ws-term">
              <p className="ws-dim">⏺ Read src/auth/session.ts</p>
              <p className="ws-dim">⏺ Update db/migrations/0042_sessions.sql</p>
              <p className="ws-add">+ create table sessions (</p>
              <p className="ws-add">+   id uuid primary key,</p>
              <p className="ws-add">+   user_id uuid not null,</p>
              <p className="ws-add">+   expires_at timestamptz not null</p>
              <p className="ws-add">+ );</p>
              <p className="ws-del">- drop table legacy_tokens;</p>
              <p className="ws-dim">⏺ Bash bun run db:migrate --env prod</p>
              <div className="ws-ask">
                <p className="ws-ask-q">Run the migration against prod?</p>
                <p className="ws-ask-opt ws-ask-on">❯ 1. Yes</p>
                <p className="ws-ask-opt">2. No, and tell Claude what to do</p>
              </div>
            </div>
          </section>
          <section className="ws-pane ws-pane-dim">
            <header className="ws-pane-head">
              <AgentMark mark="shell" />
              <span className="ws-pane-title">tests</span>
              <span className="ws-pane-meta">web · main</span>
            </header>
            <div className="ws-term">
              <p>$ bun test</p>
              <p className="ws-bar" style={{ width: '72%' }} />
              <p className="ws-bar" style={{ width: '58%' }} />
              <p className="ws-bar" style={{ width: '81%' }} />
              <p className="ws-bar" style={{ width: '46%' }} />
              <p className="ws-bar" style={{ width: '64%' }} />
              <p className="ws-bar" style={{ width: '38%' }} />
              <p className="ws-ok">128 pass · 0 fail</p>
              <p>$ git status --short</p>
              <p className="ws-bar" style={{ width: '52%' }} />
              <p>$ <span className="ws-caret" /></p>
            </div>
          </section>

          <div className="ws-palette">
            <div className="ws-search">
              <span className="ws-search-q"><span className="ws-caret" />Search tabs, agents, sessions</span>
              <span className="ws-key">esc</span>
            </div>
            <div className="ws-pal-group">Needs you</div>
            <div className="ws-pal-row ws-pal-on">
              <AgentMark mark="claude" />
              <span className="min-w-0 flex-1 truncate">Run the migration against prod?</span>
              <span className="ws-pal-meta">api · 4m</span>
              <span className="ws-key">⏎</span>
            </div>
            <div className="ws-pal-group">Tabs</div>
            <div className="ws-pal-row">
              <AgentMark mark="claude" />
              <span className="min-w-0 flex-1 truncate">migrate auth</span>
              <span className="ws-pal-meta">quiet-harbor</span>
            </div>
            <div className="ws-pal-group">Sessions</div>
            <div className="ws-pal-row">
              <span className="ws-mark ws-mark-plus">+</span>
              <span className="min-w-0 flex-1 truncate">New session</span>
              <span className="ws-pal-meta">amber-ridge</span>
            </div>
          </div>
        </div>
      </div>
    </div>
  );
}
