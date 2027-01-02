import { REPO_URL } from '@/lib/seo';
import { CopyButton } from '../copy-button';
import { DocLink } from '../doc-link';

const clone = 'git clone ' + REPO_URL + ' ~/kirx';
const recipes = [
  ['Try it without installing', clone + ' &&\n~/kirx/tools/try-trial.sh', 'Opens a separate kitty with a stand-in agent. Close it to remove the trial state.'],
  ['Install from source', clone + ' &&\n~/kirx/install.sh', 'Already cloned it? Run ~/kirx/install.sh. It backs up kitty.conf and links the checkout.'],
];

export function Install() {
  return <>
    <section id="install" aria-labelledby="install-title">
      <div className="bounds pair">
        <div className="copy">
          <h2 id="install-title">Keep your kitty.<br/>Add kirX.</h2>
          <p>Needs Linux, kitty 0.48 or newer, Python 3 and Git. Packaged releases are coming — for now, install from source.</p>
          <DocLink slug="users/install-and-update">Read the install guide</DocLink>
        </div>
        <div>{recipes.map(([title, cmd, note]) => <div className="recipe" key={title}>
          <h3>{title}</h3><div><code>{cmd}</code><CopyButton text={cmd} context={title}/></div><p>{note}</p>
        </div>)}<p className="after-install">After installing, open a new kitty and run <code>kirx doctor</code>.</p></div>
      </div>
    </section>
    <section className="bounds comparison" aria-labelledby="compare">
      <h2 id="compare">What changes?</h2>
      <dl>
        <div><dt>Plain kitty</dt><dd>GPU rendering, tabs and splits. A good fit if you already know what’s running where.</dd></div>
        <div><dt>kitty with kirX</dt><dd>The same terminal with an agent sidebar, an inbox and shortcuts to waiting panes. Linux only.</dd></div>
        <div><dt>tmux</dt><dd>A server keeps your sessions alive when you disconnect. It works over SSH from almost any terminal.</dd></div>
      </dl>
    </section>
  </>;
}
