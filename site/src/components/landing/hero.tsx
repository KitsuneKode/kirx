import { Link } from '@tanstack/react-router';
import { DocLink } from '../doc-link';
import { GitHubStars } from '../github-stars';
import { SponsorButton } from '../sponsor-button';
import { CopyButton } from '../copy-button';
import { Logo, Mascot } from '../logo';
import { Workspace } from './workspace';
import { TRY_CMD } from './install';
import { REPO, stars } from '@/lib/links';

/** The top bar: glass over the night band, outside <main>, so "Skip to content" skips it. */
export function LandingHeader() {
  return (
    <header className="glassbar dark absolute inset-x-0 top-0 z-20 text-onbrand">
      <div className="mx-auto flex h-16 w-full max-w-[1280px] items-center justify-between gap-4 px-5 md:px-8">
        <Link to="/" data-press="" className="flex min-h-11 items-center gap-3 rounded-lg font-semibold">
          <Logo size={34} textClassName="text-xl" />
        </Link>
        <div className="flex items-center gap-2 sm:gap-5">
          <nav aria-label="Primary" className="flex items-center text-sm font-medium text-onbrand-soft sm:gap-4">
            <DocLink className="inline-flex min-h-11 items-center px-2 hover:text-onbrand">Docs</DocLink>
            <Link to="/keys" className="hidden min-h-11 items-center px-2 hover:text-onbrand min-[400px]:inline-flex">Keys</Link>
            <Link to="/changelog" className="hidden min-h-11 items-center px-2 hover:text-onbrand sm:inline-flex">Changelog</Link>
          </nav>
          <SponsorButton collapse />
        </div>
      </div>
    </header>
  );
}

/**
 * The night band: a split headline over the product itself. The headline is the claim, the column beside it is the proof you can run;
 * the workspace below runs off the band's bottom edge, the kitten sitting on its top edge.
 */
export function Hero() {
  return (
    <section aria-labelledby="hero-title" className="relative">
      <div className="mx-auto grid w-full max-w-[1280px] gap-8 px-5 pt-10 md:px-8 lg:grid-cols-12 lg:items-end lg:gap-10 lg:pt-20">
        <h1 id="hero-title" data-rise="" className="t-display text-onbrand lg:col-span-7">
          The <span className="whitespace-nowrap">agent-aware</span> terminal workspace for Linux.
        </h1>
        <div data-rise="" className="flex flex-col gap-6 [animation-delay:80ms] lg:col-span-5 lg:pb-2">
          <p className="t-lead max-w-[42ch] text-onbrand-soft">
            kirX turns kitty into a multiplexer for AI coding agents: a sidebar that knows who needs you, a command palette, Rex-style panes and named sessions. Nothing leaves your machine.
          </p>
          <div className="flex flex-col gap-3 sm:flex-row sm:flex-wrap sm:items-center">
            <a href="#try" data-cta="" data-press="" className="inline-flex min-h-12 items-center justify-center gap-2 rounded-full px-6 text-base font-semibold">Try it without installing</a>
            <DocLink data-press="" className="inline-flex min-h-12 items-center justify-center gap-2 rounded-full px-6 text-base font-semibold text-onbrand shadow-[inset_0_0_0_1px_rgb(255_255_255/0.22)] hover:bg-white/10">Read the docs</DocLink>
            <GitHubStars repo={REPO} stargazersCount={stars} tone="brand" className="min-h-12 sm:min-h-12" />
          </div>
          <p className="t-small text-onbrand-soft">Formerly kittymux. Free and MIT-licensed. Command: <code className="t-mono rounded bg-white/10 px-1.5 py-0.5 text-[0.8125rem] text-onbrand">kirx</code></p>
        </div>
      </div>

      <div data-rise="" className="relative mx-auto mt-14 w-full max-w-[1240px] px-3 [animation-delay:160ms] sm:px-5 md:px-8 lg:mt-20">
        {/* the kitten sits on the window's top edge; its cropped bottom is hidden behind the frame */}
        <Mascot priority width={132} className="absolute -top-[86px] end-10 z-0 hidden sm:block lg:end-16" />
        <Workspace className="relative z-10" />
      </div>
    </section>
  );
}

/** The trial command in the band's own voice, for the closing band and the install list. */
export function TryCommand({ className }: { className?: string }) {
  return (
    <div className={className}>
      <pre className="t-mono w-full whitespace-pre-wrap rounded-xl bg-[var(--code-bg)] p-4 text-[var(--code-fg)] shadow-[inset_0_0_0_1px_rgb(255_255_255/0.08)] [overflow-wrap:anywhere]"><code>{TRY_CMD}</code></pre>
      <CopyButton text={TRY_CMD} label="Copy the trial command" className="mt-3 bg-onbrand text-[var(--stage-bg)]" />
    </div>
  );
}
