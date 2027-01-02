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
];

export function Clips() {
  return (
    <section id="in-kitty" className="clips-band" aria-labelledby="in-kitty-title">
      <div className="bounds">
        <div className="clips-head">
          <h2 id="in-kitty-title">In real kitty.</h2>
          <p>Short captures from kitty 0.51.1 with synthetic projects. One command records all of them again.</p>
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
