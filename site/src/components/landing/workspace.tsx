import { useEffect, useRef, useState, type ReactNode, type RefObject } from 'react';

export const tasks = [
  { id: 'search', name: 'Fix empty search', app: 'Codex', icon: 'codex', state: 'Working', detail: 'Checking blank queries' },
  { id: 'snapshots', name: 'Snapshots', app: 'Claude Code', icon: 'claude', state: 'Needs you', detail: 'Run bun test -u?' },
  { id: 'contrast', name: 'Check contrast', app: 'Gemini', icon: 'googlegemini', state: 'Finished', detail: 'All text passed the contrast check.' },
  { id: 'editor', name: 'search.ts', app: 'Neovim', icon: 'neovim', state: '', detail: 'src/search.ts' },
  { id: 'filters', name: 'Add query filters', app: 'Cursor', icon: 'cursor', state: 'Working', detail: 'Adding a filter for archived items' },
  { id: 'retry', name: 'Retry imports', app: 'Claude Code', icon: 'claude', state: 'Working', detail: 'Testing the retry delay' },
  { id: 'schema', name: 'Review the schema', app: 'OpenCode', icon: 'opencode', state: 'Finished', detail: 'Index on query_id looks good.' },
  { id: 'git', name: 'git status', app: 'Git', icon: 'git', state: '', detail: 'On branch main' },
];
export type Task = (typeof tasks)[number];

export function Keys({ chord }: { chord: string }) {
  return <span className="keys">{chord.split(' ').map(key => <kbd key={key}>{key}</kbd>)}</span>;
}

// A paused demo spends no time advancing its script, including in a background tab.
export function usePlayback(ref: RefObject<HTMLElement | null>) {
  const [playing, setPlaying] = useState(false);
  useEffect(() => {
    const motion = matchMedia('(prefers-reduced-motion: reduce)');
    let visible = false;
    const update = () => setPlaying(visible && !document.hidden && !motion.matches);
    const observer = new IntersectionObserver(([entry]) => {
      visible = entry.intersectionRatio >= 0.35;
      update();
    }, { threshold: 0.35 });
    if (ref.current) observer.observe(ref.current);
    motion.addEventListener('change', update);
    document.addEventListener('visibilitychange', update);
    return () => {
      observer.disconnect();
      document.removeEventListener('visibilitychange', update);
      motion.removeEventListener('change', update);
    };
  }, [ref]);
  return playing;
}

export function TaskRow({ task, selected, choose, preview, stacked = false }: {
  task: Task; selected: boolean; choose: () => void; preview?: (show: boolean) => void; stacked?: boolean;
}) {
  const showDetail = ['Needs you', 'Failed'].includes(task.state);
  const visible = [task.name, showDetail ? task.detail : ''].filter(Boolean).join(' ');
  const extra = [task.app, task.state, !showDetail ? task.detail : ''].filter(Boolean).join(', ');
  const label = extra ? `${visible}, ${extra}` : visible;
  return (
    <button type="button" className="task" data-task={task.id} data-state={task.state}
      aria-label={label}
      aria-pressed={selected} onClick={choose}
      onPointerEnter={e => { if (e.pointerType === 'mouse') preview?.(true); }}
      onPointerLeave={() => preview?.(false)} onFocus={() => preview?.(true)} onBlur={() => preview?.(false)}>
      <span className={stacked ? 'tile stacked' : 'tile'}><img alt="" width="20" height="20" src={'/brand/tiles/' + task.icon + '.png'} /></span>
      <span className="task-title">{task.name}</span>{' '}
      {showDetail && <span className="detail">{task.detail}</span>}
      <span className="mark" aria-hidden="true">{{ Working: '⋯', Finished: '✓', Failed: '!' }[task.state]}</span>
    </button>
  );
}

export function Preview({ task, rowIndex }: { task: Task; rowIndex?: number }) {
  const top = rowIndex === undefined ? undefined : `${3.3 + Math.min(rowIndex, 4) * 3.05}em`;
  return (
    <div className="peek" role="status" style={top ? { top } : undefined}>
      <strong>{task.name}</strong>
      <div>{['filters', 'retry', 'schema', 'git'].includes(task.id) ? 'api' : 'orchard'} · {task.app}</div>
      <div className="peek-info">
        <strong className={task.state === 'Needs you' ? 'waiting' : task.state === 'Finished' ? 'good' : ''}>
          {task.state === 'Needs you' ? 'Waiting for permission' : task.state || 'Idle'}
        </strong>
        {task.detail}
      </div>
    </div>
  );
}

export function SidebarIcon() {
  return <svg viewBox="0 0 18 18" aria-hidden="true"><rect x="2" y="3.5" width="14" height="11" rx="2.5"/><path d="M7 4v10"/></svg>;
}

export function Pane({ title, children, folder = 'orchard', icon, active = true }: {
  title: string; children: ReactNode; folder?: string; icon?: string; active?: boolean;
}) {
  return (
    <div className={active ? 'pane active' : 'pane'}>
      <div className="pane-top">
        {icon ? <i style={{ maskImage: 'url(/brand/marks/' + icon + '.svg)' }} /> : <span aria-hidden="true">❯_</span>}
        <span className="pane-title">{title}</span><span className="folder">{folder.includes(':') || folder.startsWith('~') ? folder : `~/code/${folder}`}</span>
        {active && <svg aria-hidden="true" className="pane-tools" viewBox="0 0 112 16" fill="none" stroke="currentColor" strokeWidth="1.15" strokeLinecap="round" strokeLinejoin="round">
          <rect x="2" y="2" width="12" height="12" rx="2"/><rect x="26" y="2" width="12" height="12" rx="2"/>
          <path d="M8 2v12M26 8h12M53 10h-4V1h9v4"/><rect x="53" y="5" width="9" height="9" rx="1"/>
          <path d="M75 10v3h3m-3 0 4-4m6-3V3h-3m3 0-4 4m19-3 8 8m0-8-8 8"/>
        </svg>}
      </div>
      <div className="term-code">{children}</div>
    </div>
  );
}

export function SearchPane() {
  return (
    <Pane title="Fix empty search" icon="openai">
      <div className="command">› Fix blank searches</div>
      <p><b>• Explored</b><br/><span className="dim">　└ Read search.ts, search.test.ts</span></p>
      <p className="explanation">• Spaces slip past the empty check.<br/>　I’ll trim the query first.</p>
      <p><b>• Edited</b> src/search.ts <span className="good">+2</span> <span className="bad">−1</span></p>
      <div className="diff">
        <div>18　<span className="purple">const</span> q = input.value</div>
        <div className="bad">19 − if (!q) return []</div>
        <div className="good">19 + const term = q.trim()</div>
        <div className="good">20 + if (!term) return []</div>
      </div>
      <p>• Working <span className="dim">(12s · esc to interrupt)</span></p>
      <div className="command dim">› <i className="caret" /> Ask a follow-up</div>
    </Pane>
  );
}

function Editor({ active = false }) {
  return (
    <Pane title="search.ts" icon="neovim" active={active}>
      <span className="dim">17</span> <span className="purple">function</span> <span className="gold">search</span>(input) {'{'}<br/>
      <span className="dim">18</span>　<span className="purple">const</span> q = input.value<br/>
      <span className="dim">19</span>　<span className="purple">const</span> term = q.<span className="gold">trim</span>()<br/>
      <span className="dim">20</span>　<span className="purple">if</span> (!term) <span className="purple">return</span> []<br/>
      <span className="dim">21</span>　<span className="purple">return</span> index.<span className="gold">find</span>(term)<br/>
      <span className="dim">22</span> {'}'}<div className="vim">NORMAL　search.ts<span>19:12</span></div>
    </Pane>
  );
}

type Decision = 'yes' | 'no' | null;

function Snapshots({ decision, answer }: { decision: Decision; answer: (choice: Decision) => void }) {
  return (
    <Pane icon="claude" title="Snapshots">
      <div className="command">❯ Update the empty state</div>
      <p><b>● Update</b>(src/Search.tsx)</p>
      <div className="diff"><div className="bad">31 − No results</div><div className="good">31 + Try another search</div></div>
      <p>● Two snapshots changed.</p>
      <div className="request"><b className="gold">Bash command</b><br/>　bun test -u</div>
      {decision ? <p role="status">{decision === 'yes' ? '● Updating snapshots…' : 'Cancelled. No snapshots changed.'}</p> :
        <div className="options">
          Do you want to proceed?
          <button type="button" data-answer="yes" onClick={() => answer('yes')}>❯ 1. Yes</button>
          <button type="button" data-answer="no" onClick={() => answer('no')}>　2. No</button>
        </div>}
    </Pane>
  );
}

function TaskPane({ task }: { task: Task }) {
  const output: Record<string, string> = {
    filters: '• Edited src/filters.ts\n  + includeArchived: false\n\n• Running filter tests…',
    retry: '● Read src/imports.ts\n\n● Running retry.test.ts…',
    schema: '✓ Reviewed migrations/queries.sql\n✓ No changes needed',
    contrast: '✓ Text on paper\n✓ Text on selected rows\n✓ Secondary text',
    git: 'Changes not staged for commit\n\n  modified: src/filters.ts',
  };
  return <Pane title={task.name} folder={tasks.indexOf(task) >= 4 ? 'api' : 'orchard'}>
    <div className="command">{task.app}　{task.name}</div>
    <p>{task.detail}</p><p className="whitespace-pre-wrap">{output[task.id]}</p>
    <p className="dim">{task.state} <i className="caret"/></p>
  </Pane>;
}

export function Workspace() {
  const workspace = useRef<HTMLDivElement>(null);
  const playback = usePlayback(workspace);
  const [manual, setManual] = useState(false);
  const [selected, select] = useState('search');
  const [decision, setDecision] = useState<Decision>(null);
  const [compact, setCompact] = useState<boolean>();
  const [peek, setPeek] = useState<string | null>(null);
  const [activity, setActivity] = useState(false);
  const [filter, setFilter] = useState<string | null>(null);
  const search = useRef<HTMLInputElement>(null);
  const touched = () => setManual(true);
  const choose = (id: string) => {
    setPeek(null);
    select(id);
    setFilter(null);
    if (matchMedia('(max-width: 720px)').matches) setCompact(true);
  };
  const answer = (choice: Decision) => {
    setDecision(choice);
    setPeek(null);
  };
  const reset = () => {
    setManual(true);
    setCompact(undefined);
    setActivity(false);
    setPeek(null);
    setFilter(null);
    select('search');
    setDecision(null);
  };
  useEffect(() => {
    if (manual || !playback || decision) return;
    const timer = selected === 'search'
      ? setTimeout(() => select('snapshots'), 3000)
      : setTimeout(() => setDecision('yes'), 3400);
    return () => clearTimeout(timer);
  }, [manual, playback, selected, decision]);
  useEffect(() => {
    if (filter !== null) search.current?.focus({ preventScroll: true });
  }, [filter]);
  useEffect(() => {
    function onKey(event: KeyboardEvent) {
      if (event.defaultPrevented || event.repeat || event.isComposing || event.metaKey || event.shiftKey ||
          !event.altKey || !event.ctrlKey || event.key.toLowerCase() !== 'y' || event.getModifierState('AltGraph')) return;
      const el = workspace.current;
      if (!el || (event.target !== document.body && !el.contains(event.target as Node)) ||
          (event.target as HTMLElement).matches('input,textarea,[contenteditable]')) return;
      const rect = el.getBoundingClientRect();
      if (rect.top >= innerHeight || rect.bottom <= 0) return;
      touched();
      choose('snapshots');
    }
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, []);
  const rows = tasks.map(t => t.id === 'snapshots' && decision ? {
    ...t, state: decision === 'yes' ? 'Working' : '', detail: decision === 'yes' ? 'Updating snapshots' : 'Cancelled',
  } : t);
  const active = rows.find(t => t.id === selected)!;
  const groups = activity ? ['Needs you', 'Working', 'Finished', 'Other tabs'] : ['orchard', 'api'];
  const hovered = rows.find(t => t.id === peek);
  const hoveredIdx = hovered ? rows.indexOf(hovered) : undefined;
  return (
    <div id="workspace" ref={workspace} role="group" aria-label="Try kirX with six simulated agents"
      onFocusCapture={touched} onPointerDownCapture={touched}
      onPointerMove={e => { if (e.movementX || e.movementY) touched(); }}
      onKeyDown={e => { if (e.key === 'Escape') { setPeek(null); setFilter(null); } }}>
      <div className="window hero-window terminal" data-compact={compact}>
        <div className="sidebar">
          <div className="bar-tools">
            <button type="button" id="compact" aria-label="Toggle compact sidebar" onClick={() => {
              setPeek(null);
              setCompact(!(compact ?? matchMedia('(max-width: 720px)').matches));
            }}>
              <SidebarIcon/>
            </button>
            <button type="button" aria-label="Search tabs" onClick={() => setFilter(filter === null ? '' : null)}>
              <svg viewBox="0 0 18 18" aria-hidden="true"><circle cx="8" cy="8" r="5"/><path d="m12 12 4 4"/></svg>
            </button>
            <button type="button" aria-label="Group by activity" aria-pressed={activity} onClick={() => setActivity(!activity)}>
              <svg viewBox="0 0 18 18" aria-hidden="true"><path d="M6 5h9M6 9h9M6 13h9M3 5h.2M3 9h.2M3 13h.2"/></svg>
              {!decision && <i className="dot"/>}
            </button>
          </div>
          {groups.map(group => {
            const list = rows.filter((t, i) => group === (activity ? t.state || 'Other tabs' : i < 4 ? 'orchard' : 'api'));
            return list.length > 0 && <div key={group} className="task-list">
              <div className="project">{group}</div>
              {list.map(t => <TaskRow key={t.id} task={t} selected={selected === t.id}
                stacked={t.id === 'search'} choose={() => choose(t.id)} preview={on => setPeek(on ? t.id : null)}/>)}
            </div>;
          })}
          {hovered && <Preview task={hovered} rowIndex={hoveredIdx}/>}
        </div>
        <div className="panes" key={selected}>
          {selected === 'search' ? <>
            <SearchPane/>
            <div className="aux"><Editor/>
              <Pane title="zsh" active={false}>
                <span className="gold">orchard</span> <span className="purple">main</span> ❯ bun test search
                <p>search.test.ts<br/><span className="good">✓</span> ignores empty queries<br/><span className="good">✓</span> trims leading spaces<br/><span className="good">✓</span> finds an exact match</p>
                <p><span className="good">8 pass</span>　0 fail　[42ms]</p>
              </Pane>
            </div>
          </> : selected === 'snapshots' ? <Snapshots decision={decision} answer={answer}/>
            : selected === 'editor' ? <Editor active /> : <TaskPane task={active}/>}
        </div>
        {filter !== null && <div className="tab-search" role="dialog" aria-label="Search tabs">
          <div><input type="search" value={filter} ref={search} aria-label="Search tabs" placeholder="Search tabs" onChange={e => setFilter(e.target.value)}/>
          <button type="button" onClick={() => setFilter(null)}>Close</button></div>
          {rows.filter(t => t.name.toLowerCase().includes(filter.toLowerCase())).map(t =>
            <button type="button" key={t.id} onClick={() => choose(t.id)}>{t.name}</button>)}
        </div>}
      </div>
      <div className="hero-actions">
        <button type="button" id="jump" aria-keyshortcuts="Control+Alt+Y" onClick={() => choose('snapshots')}>
          <Keys chord="Ctrl Alt Y"/><span>{decision ? 'Go to Claude' : 'Jump to Claude’s question'}</span>
        </button>
        <button type="button" id="reset" onClick={reset}>Reset</button>
      </div>
      <span className="sr-only" role="status">{manual && [active.name, active.state, active.detail].join('. ')}</span>
    </div>
  );
}
