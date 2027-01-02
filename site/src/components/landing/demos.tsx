import { useEffect, useRef, useState } from 'react';
import { Keys, Pane, Preview, SearchPane, TaskRow, tasks, usePlayback } from './workspace';

function Answer() {
  const [view, set] = useState('request');
  const request = view === 'request';
  return (
    <section id="answer" className="bounds pair" aria-labelledby="answer-title">
      <div className="copy">
        <h2 id="answer-title">Answer without switching tabs.</h2>
        <p>Turn on Claude’s permission hook and you can allow or deny a command right in Activity.</p>
        <button className="how" onClick={() => set('activity')}><Keys chord="Ctrl Alt G"/> Open Activity</button>
        <button className="how" onClick={() => set('request')}><Keys chord="Tab"/> Read the request</button>
      </div>
      <div className="answer-art">
        <div className="popup answer-card">
          <div className="pop-title">{view === 'activity' ? 'Activity' : 'Snapshots'}
            <button data-reset="" onClick={() => set('request')}>Reset</button></div>
          {request ? <>
            <code>Run: bun test -u<br/>in /work/orchard</code>
            <div className="project">Answer</div>
            <button onClick={() => { const jump = document.getElementById('jump'); jump?.click(); jump?.focus({preventScroll:true}); document.getElementById('workspace')?.scrollIntoView({block:'center'}); }}>Go to its pane</button>
            <button data-answer="yes" onClick={() => set('Allowed')}>Allow</button>
            <button data-answer="no" onClick={() => set('Denied')}>Deny</button>
          </> : view === 'activity' ? <>
            <div className="project">Needs you</div>
            <TaskRow task={tasks[1]} selected={true} choose={() => set('request')}/>
            <div className="project">Working</div>
            <TaskRow task={tasks[0]} selected={false} choose={() => set('search')}/>
          </> : view === 'search' ? <><code>Fix empty search<br/>Checking blank queries</code><button onClick={() => set('activity')}>Back to Activity</button></> :
            <><code role="status">{view}. Sent to Claude’s permission hook.</code>
              <p>{view === 'Allowed' ? 'Running bun test -u…' : 'Command cancelled.'}</p>
              <button onClick={() => set('request')}>Try again</button></>}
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
          <p>Point at a tab to read the latest message. On a phone, tap an icon to try it.</p>
          <div className="how"><Keys chord="Ctrl Alt &#92;"/> Switch to compact</div>
        </div>
        <div className="rail-art">
          <div className="window terminal mini">
            <div className="sidebar">
              <div className="mini-symbol" aria-hidden="true">◫</div>
              {tasks.slice(0,6).map((t,i) => <TaskRow key={t.id} task={t} selected={i === 0} stacked={!i}
                choose={() => set(i)} preview={on => { if (on) set(i); }}/>)}
            </div>
            <div className="panes"><SearchPane/></div>
            <Preview task={tasks[index]}/>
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
  const [paused, pause] = useState(false);
  useEffect(() => {
    if (!play || paused) return;
    const timer = setInterval(() => setCount(c => c + 1), 480);
    return () => clearInterval(timer);
  }, [play, paused]);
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
          <div className="window terminal">
            <div className="sidebar">
              <div className="project">api</div>
              <div className="task"><img width="20" height="20" src="/brand/tiles/git.png" alt=""/>git status</div>
              {!closed && <div className="task" aria-current="true"><img width="20" height="20" alt="" src="/brand/tiles/cursor.png"/>Add query filters</div>}
              <button className="undo-row" data-close="" onClick={() => closed ? restore() : setClosed(true)}>
                {closed ? <>Closed Add query filters <b>Undo</b></> : 'Close tab again'}
              </button>
            </div>
            <div className="panes"><Pane title={closed ? 'git status' : 'Add query filters'} folder="api">
              {closed ? <>❯ git status<p>On branch main</p><p>Changes not staged<br/>　src/filters.ts</p></> :
                <>❯ bun test --watch<p className="good">✓ {count} checks passed</p><p>Still running…</p></>}
            </Pane></div>
          </div>
          <button id="undo-key" aria-label={closed ? 'Undo close' : 'Close tab again'} onClick={() => closed ? restore() : setClosed(true)}>
            <img width="680" height="680" loading="lazy" src="/brand/undo.webp" alt=""/>
          </button>
          <div className="count"><span role="status">{closed ? 'Tab closed' : 'Still running'}</span> · {count} checks
            {play && <button onClick={() => pause(!paused)}>{paused ? 'Resume' : 'Pause'}</button>}
          </div>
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
        <p>Connect to a Rex server over SSH. Pick a tab on the build machine just like a local one.</p>
      </div>
      <div className="window terminal">
        <div className="sidebar">
          <div className="project">orchard</div>
          <button className="task" aria-pressed={!remote} onClick={() => set(false)}><img src="/brand/tiles/neovim.png" alt="" width="20" height="20"/>search.ts</button>
          <div className="project">api · buildbox</div>
          <button data-remote="" className="task" aria-pressed={remote} onClick={() => set(true)}><img src="/brand/tiles/shell.png" alt="" width="20" height="20"/>Run tests</button>
        </div>
        <div className="panes" aria-live="polite">
          {remote ? <Pane title="Run tests" folder="api"><span className="gold">buildbox</span> ❯ bun test<p className="good">✓ filters<br/>✓ search<br/>✓ imports</p><p>12 pass　0 fail</p></Pane> :
            <Pane title="search.ts" icon="neovim"><span className="purple">const</span> q = input.value<br/><span className="purple">const</span> term = q.trim()<br/>if (!term) return []<p>return index.find(term)</p></Pane>}
        </div>
      </div>
      <small>Try “Run tests”. SSH must allow Unix socket forwarding.</small>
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
        <div className="pop-title">Usage <button data-usage="" aria-pressed={weekly} onClick={() => set(!weekly)}>{weekly ? 'Show all' : 'Weekly only'}</button></div>
        {['Codex','Claude Code'].map((agent, i) => <div key={agent}>
          <div className="project">{agent}</div>
          {['5 hours','Week'].map((period,j) => {
            const n = i * 2 + j;
            const value = [69,32,48,21][n];
            return (!weekly || j === 1) && <div className="meter" key={period}>
              <span>{period}</span><span>back in {['44m','4d 6h','2h 30m','5d 22h'][n]}</span>
              <i aria-hidden="true"><i style={{width:value+'%'}}/></i>{value}%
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
  return <><Answer/><Narrow/><Undo/><div className="bounds duet"><Remote/><Usage/></div></>;
}
