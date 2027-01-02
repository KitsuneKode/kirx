import { Clip, type ClipProps } from './clip';

const CLIPS: ClipProps[] = [
  {
    slug: '03-waiting',
    label: 'Four agents working; one asks a question, the blue dot appears, and Ctrl+Alt+Y jumps straight there',
    sentence: 'Four agents work in the background. When one asks a question, the blue dot appears — and Ctrl+Alt+Y takes you straight there.',
  },
  {
    slug: '06-palette',
    label: 'Command palette: press one shortcut, type three letters, press Enter to jump to that tab',
    sentence: 'One key opens the command palette over your panes. Type three letters, press Enter, and you’re on that tab.',
  },
  {
    slug: '01-undo',
    label: 'Close a tab by mistake, press Undo, and the same running program comes back still counting',
    sentence: 'Close a tab by mistake, press Undo within 30 seconds, and the same program returns still counting.',
  },
  {
    slug: '04-drag',
    label: 'Drag a pane title bar onto another tab in the sidebar to move the split across',
    sentence: 'Drag a pane’s title bar onto another tab in the sidebar to move that split across.',
  },
  {
    slug: '02-survive',
    label: 'Kill kitty while a local Rex workspace runs, open it again, and the running program comes back still counting',
    sentence: 'In a local Rex workspace, you can kill kitty completely and open it again with the running program still alive.',
    note: 'Ordinary kitty tabs stop on quit; persistent workspaces use a local Rex server.',
  },
  {
    slug: '05-reconnect',
    label: 'Connection to a remote machine drops, the pane keeps its screen and says so, then reconnects on its own',
    sentence: 'Cut the link to a remote machine and the pane keeps its screen, says so, and reconnects on its own.',
    note: 'Remote Rex over SSH (beta). Keys typed while offline are not sent.',
  },
];

export function Clips() {
  return (
    <section id="in-kitty" className="clips-band" aria-labelledby="in-kitty-title">
      <div className="bounds">
        <div className="clips-head">
          <h2 id="in-kitty-title">In real kitty.</h2>
          <p>Six short captures from kitty 0.51.1 with synthetic projects. One command records all of them again.</p>
        </div>
        <div className="clips-list">
          {CLIPS.map((c) => (
            <Clip key={c.slug} {...c} />
          ))}
        </div>
      </div>
    </section>
  );
}
