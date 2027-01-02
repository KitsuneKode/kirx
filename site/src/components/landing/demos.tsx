import { useEffect, useRef, useState } from 'react';
import { ClipFrame } from './clip';
import { Keys, Pane, Preview, SearchPane, SidebarIcon, TaskRow, tasks, usePlayback } from './workspace';

function Answer() {
  const [view, set] = useState('request');
  const request = view === 'request';
  return (
    <section id="answer" className="bounds pair" aria-labelledby="answer-title">
      <div className="copy">
        <h2 id="answer-title">Answer without switching tabs.</h2>
        <p>Turn on Claude’s permission hook and you can allow or deny a command right in Activity.</p>
        <button type="button" className="how" aria-pressed={view === 'activity'} onClick={() => set('activity')}><Keys chord="Ctrl Alt G"/> Open Activity</button>
        <button type="button" className="how" aria-pressed={request} onClick={() => set('request')}><Keys chord="Tab"/> Read the request</button>
      </div>
      <div className="answer-art">
        <div className="popup answer-card">
          <div className="pop-title">{view === 'activity' ? 'Activity' : 'Snapshots'}
            <button type="button" data-reset="" onClick={() => set('request')}>Reset</button></div>
          {request ? <>
            <code>Run: bun test -u<br/>in /work/orchard</code>
            <div className="project">Answer</div>
            <button type="button" onClick={() => { const jump = document.getElementById('jump'); jump?.click(); jump?.focus({ preventScroll: true }); document.getElementById('workspace')?.scrollIntoView({ block: 'center' }); }}>Go to its pane</button>
            <button type="button" data-answer="yes" onClick={() => set('Allowed')}>Allow</button>
            <button type="button" data-answer="no" onClick={() => set('Denied')}>Deny</button>
          </> : view === 'activity' ? <>
            <div className="project">Needs you</div>
            <TaskRow task={tasks[1]} selected={true} choose={() => set('request')}/>
            <div className="project">Working</div>
            <TaskRow task={tasks[0]} selected={false} choose={() => set('search')}/>
          </> : view === 'search' ? <><code>Fix empty search<br/>Checking blank queries</code><button type="button" onClick={() => set('activity')}>Back to Activity</button></> :
            <><code role="status">{view}. Sent to Claude’s permission hook.</code>
              <p>{view === 'Allowed' ? 'Running bun test -u…' : 'Command cancelled.'}</p>
              <button type="button" onClick={() => set('request')}>Try again</button></>}
          <div className="hint">{request ? 'Goes to Claude’s permission hook' : 'Demo only · No commands run here'}</div>
        </div>
      </div>
    </section>
  );
}

function Narrow() {
  const [index, set] = useState(1);
  return (
    <section id="narrow" aria-labelledby="narrow-title">
      <div className="bounds pair">
        <div className="copy"><h2 id="narrow-title">Just the icons. <span>Until you hover.</span></h2>
          <p>Collapse the sidebar to a 48 px rail. Point at any icon to read the latest message, or tap one to preview it.</p>
          <div className="how"><Keys chord="Ctrl Alt &#92;"/> Switch to compact</div>
        </div>
        <div className="rail-art">
          <div className="window terminal mini">
            <div className="sidebar">
              <div className="mini-symbol" aria-hidden="true"><SidebarIcon/></div>
              {tasks.slice(0, 6).map((t, i) => <TaskRow key={t.id} task={t} selected={i === index} stacked={!i}
                choose={() => set(i)} preview={on => { if (on) set(i); }}/>)}
              <div className="mini-foot" aria-hidden="true">
                <svg viewBox="0 0 18 18"><circle cx="8" cy="8" r="5"/><path d="m12 12 4 4"/></svg>
                <svg viewBox="0 0 18 18"><path d="M6 5h9M6 9h9M6 13h9M3 5h.2M3 9h.2M3 13h.2"/></svg>
                <svg viewBox="0 0 18 18"><path d="M9 4v10M4 9h10"/></svg>
              </div>
            </div>
            <div className="panes"><SearchPane/></div>
            <Preview task={tasks[index]} rowIndex={index}/>
          </div>
        </div>
      </div>
    </section>
  );
}

function Undo() {
  const ref = useRef<HTMLDivElement>(null);
  const play = usePlayback(ref);
  const [closed, setClosed] = useState(true);
  const [count, setCount] = useState(38);
  useEffect(() => {
    if (!play) return;
    const timer = setInterval(() => setCount(c => c + 1), 480);
    return () => clearInterval(timer);
  }, [play]);
  function restore() {
    setCount(c => c + 1);
    setClosed(false);
  }
  return (
    <section id="undo" aria-labelledby="undo-title">
      <div className="bounds pair">
        <div className="copy">
          <h2 id="undo-title">Closed the wrong tab?</h2>
          <p>Press Undo within 30 seconds. The tab comes back with the same program still running.</p>
          <div className="how"><Keys chord="Ctrl Alt Shift Backspace"/></div>
          <small>You can change the time limit. The last tab in a window closes for good.</small>
        </div>
        <div className="undo-art" ref={ref}>
          <div className="undo-stage">
            <div className="window terminal">
              <div className="sidebar">
                <div className="project">orchard</div>
                <div className="task" data-state="Needs you"><span className="tile"><img width="20" height="20" src="/brand/tiles/claude.png" alt=""/></span><span className="task-title">Snapshots</span><span className="mark" aria-hidden="true"/></div>
                <div className="task" data-state="Finished"><span className="tile"><img width="20" height="20" src="/brand/tiles/googlegemini.png" alt=""/></span><span className="task-title">Check contrast</span><span className="mark" aria-hidden="true">✓</span></div>
                <div className="project">api</div>
                <div className="task" aria-current={closed ? 'true' : undefined}><span className="tile"><img width="20" height="20" src="/brand/tiles/git.png" alt=""/></span><span className="task-title">git status</span></div>
                {!closed && <div className="task" aria-current="true" data-state="Working"><span className="tile"><img width="20" height="20" alt="" src="/brand/tiles/cursor.png"/></span><span className="task-title">Add query filters</span><span className="mark" aria-hidden="true">⋯</span></div>}
                <button type="button" className="undo-row" data-close="" onClick={() => closed ? restore() : setClosed(true)}>
                  {closed ? <><span>Closed Add query filters</span> <b>Undo</b></> : <span>Close tab again</span>}
                </button>
              </div>
              <div className="panes"><Pane title={closed ? 'git status' : 'Add query filters'} folder="api">
                {closed ? <>❯ git status<p>On branch main</p><p>Changes not staged<br/>　src/filters.ts</p><p className="dim undo-live" role="status">Hidden tab still running: {count} checks</p></> :
                  <>❯ bun test --watch<p className="good">✓ {count} checks passed</p><p role="status">Still running…</p></>}
              </Pane></div>
            </div>
          </div>
          <button type="button" id="undo-key" aria-label={closed ? 'Undo close' : 'Close tab again'} onClick={() => closed ? restore() : setClosed(true)}>
            <img width="680" height="680" loading="lazy" src="/brand/undo.webp" alt=""/>
          </button>
        </div>
      </div>
      <div className="bounds undo-proof">
        <p>Close a running test watcher, press Undo, and the counter returns higher than when it left.</p>
        <ClipFrame slug="01-undo" label="Close a tab by mistake, press Undo, and the same program returns still counting" />
      </div>
    </section>
  );
}

function Survive() {
  return (
    <section id="survive" className="bounds feature-center" aria-labelledby="survive-title">
      <div className="copy">
        <h2 id="survive-title">Kill the terminal. Keep the work.</h2>
        <p>In a local Rex workspace, you can kill kitty and open it again with your running programs still alive. Ordinary kitty tabs stop on quit.</p>
      </div>
      <div className="center-stage">
        <ClipFrame slug="02-survive" label="Kill kitty with a Rex workspace open, reopen it, and the running program comes back still counting" />
      </div>
    </section>
  );
}

function Drag() {
  return (
    <section id="drag" aria-labelledby="drag-title">
      <div className="bounds pair">
        <div className="copy">
          <h2 id="drag-title">Drag a split to another tab.</h2>
          <p>Grab a pane card header and drop it onto any tab in the sidebar. The split moves straight across without a command.</p>
          <div className="how"><Keys chord="Ctrl Alt Shift J"/> Or join from the keyboard</div>
        </div>
        <div className="drag-stage">
          <ClipFrame slug="04-drag" label="Drag a pane header onto another tab in the sidebar to move the split across" />
        </div>
      </div>
    </section>
  );
}

function Remote() {
  const [remote, set] = useState(false);
  return (
    <section id="remote" aria-labelledby="remote-title">
      <div className="copy">
        <h2 id="remote-title">Two machines.<br/>One sidebar.</h2>
        <p>Connect to a Rex server over SSH (beta). Pick a tab on the build machine just like a local one.</p>
      </div>
      <div className="window terminal">
        <div className="sidebar">
          <div className="project">orchard</div>
          <button type="button" className="task" aria-pressed={!remote} onClick={() => set(false)}>
            <span className="tile"><img src="/brand/tiles/neovim.png" alt="" width="20" height="20"/></span>
            <span className="task-title">search.ts</span>
          </button>
          <div className="project">api · buildbox</div>
          <button type="button" data-remote="" className="task" aria-pressed={remote} onClick={() => set(true)}>
            <span className="tile"><img src="/brand/tiles/shell.png" alt="" width="20" height="20"/></span>
            <span className="task-title">Run tests</span>
          </button>
        </div>
        <div className="panes" aria-live="polite">
          {remote ? <Pane title="Run tests" folder="buildbox:~/code/api"><span className="gold">buildbox</span> ❯ bun test<p className="good">✓ filters<br/>✓ search<br/>✓ imports</p><p>12 pass　0 fail</p></Pane> :
            <Pane title="search.ts" icon="neovim"><span className="purple">const</span> q = input.value<br/><span className="purple">const</span> term = q.trim()<br/>if (!term) return []<p>return index.find(term)</p></Pane>}
        </div>
      </div>
      <small>Try “Run tests”. If the link drops, the pane keeps its screen, says so, and reconnects on its own.</small>
      <div className="remote-proof">
        <ClipFrame slug="05-reconnect" label="Network link to a remote machine drops, the pane says so while keeping its screen, then reconnects automatically" />
      </div>
    </section>
  );
}

function Usage() {
  const [weekly, set] = useState(false);
  return (
    <section id="usage" aria-labelledby="usage-title">
      <div className="copy"><h2 id="usage-title">How much<br/>is left?</h2>
        <p>Check how much you’ve used and when each limit resets. Live provider quotas are opt-in.</p></div>
      <div className="popup meters">
        <div className="pop-title">Usage <button type="button" data-usage="" aria-pressed={weekly} onClick={() => set(!weekly)}>{weekly ? 'Show all' : 'Weekly only'}</button></div>
        {['Codex', 'Claude Code'].map((agent, i) => <div key={agent}>
          <div className="project">{agent}</div>
          {['5 hours', 'Week'].map((period, j) => {
            const n = i * 2 + j;
            const value = [69, 32, 48, 21][n];
            return (!weekly || j === 1) && <div className="meter" key={period}>
              <span>{period}</span><span>back in {['44m', '4d 6h', '2h 30m', '5d 22h'][n]}</span>
              <i aria-hidden="true"><i style={{ width: value + '%' }}/></i><span className="pct">{value}%</span>
            </div>;
          })}
        </div>)}
        <span className="sr-only" role="status">{weekly ? 'Weekly limits' : 'All limits'}</span>
      </div>
      <small>Sample quotas. Open Usage with <Keys chord="Ctrl Alt U"/>.</small>
    </section>
  );
}

export function Demos() {
  return <><Answer/><Narrow/><Undo/><Survive/><Drag/><div className="bounds duet"><Remote/><Usage/></div></>;
}
