import { IconArrowRight } from '@tabler/icons-react';
import { Link } from '@tanstack/react-router';
import { DocLink } from '../doc-link';
import { GitHubStars } from '../github-stars';
import { SponsorButton } from '../sponsor-button';
import { CopyButton } from '../copy-button';
import { Logo, Mascot } from '../logo';
import { Workspace } from './workspace';
import { TRY_CMD } from './install';
import { REPO, stars } from '@/lib/links';

/** Floating glass navigation bar over the night stage (outside <main>, skipped by "Skip to content"). */
export function LandingHeader() {
  return (
    <header className="dark absolute inset-x-0 top-0 z-20 px-3 pt-3 text-onbrand sm:px-5 md:px-8">
      <div className="glassnav mx-auto flex h-14 w-full max-w-[1220px] items-center justify-between gap-3 rounded-2xl px-4 sm:px-5">
        <Link to="/" data-press="" className="flex min-h-11 items-center gap-2.5 rounded-lg font-semibold">
          <Logo size={30} textClassName="text-lg" />
        </Link>
        <nav aria-label="Primary" className="flex items-center gap-1 text-sm font-medium text-onbrand-soft sm:gap-2">
          <DocLink className="inline-flex min-h-11 items-center rounded-lg px-2.5 transition-colors duration-150 hover:bg-white/8 hover:text-onbrand">Docs</DocLink>
          <DocLink slug="users/coming-from-tmux-zellij-or-rex" className="hidden min-h-11 items-center rounded-lg px-2.5 transition-colors duration-150 hover:bg-white/8 hover:text-onbrand md:inline-flex">Migration</DocLink>
          <Link to="/keys" className="hidden min-h-11 items-center rounded-lg px-2.5 transition-colors duration-150 hover:bg-white/8 hover:text-onbrand min-[420px]:inline-flex">Keys</Link>
          <Link to="/changelog" className="hidden min-h-11 items-center rounded-lg px-2.5 transition-colors duration-150 hover:bg-white/8 hover:text-onbrand sm:inline-flex">Changelog</Link>
        </nav>
        <div className="flex items-center gap-2">
          <GitHubStars repo={REPO} stargazersCount={stars} tone="brand" className="hidden min-h-9 sm:inline-flex sm:min-h-9" />
          <SponsorButton collapse className="min-h-9 sm:min-h-9" />
        </div>
      </div>
    </header>
  );
}

/**
 * The night hero band: linked migration note, commanding Space Grotesk display headline,
 * crisp subhead, unified single-row action bar, inline copyable trial command, and the live
 * interactive Stageshow workspace framed in a shader glass bezel.
 */
export function Hero() {
  return (
    <section aria-labelledby="hero-title" className="relative pb-16 lg:pb-20">
      <div className="mx-auto flex w-full max-w-[1220px] flex-col items-start px-5 pt-10 md:px-8 lg:pt-16">
        <DocLink
          slug="users/coming-from-tmux-zellij-or-rex"
          data-rise=""
          data-press=""
          className="group inline-flex min-h-9 items-center gap-2 rounded-full bg-white/6 px-3.5 py-1.5 text-[0.8125rem] font-medium text-onbrand-soft shadow-[inset_0_1px_0_rgb(255_255_255/0.12),0_0_0_1px_rgb(255_255_255/0.10)] transition-colors duration-150 hover:bg-white/10 hover:text-onbrand"
        >
          <span>Formerly kittymux — coming from tmux, zellij or Rex?</span>
          <IconArrowRight aria-hidden="true" className="size-3.5 text-pink motion-safe:transition-transform motion-safe:duration-150 group-hover:translate-x-0.5" stroke={2} />
        </DocLink>

        <h1 id="hero-title" data-rise="" className="t-display hero-headline mt-6 max-w-[18ch] [animation-delay:40ms]">
          The <span className="whitespace-nowrap">agent-aware</span> terminal workspace for Linux.
        </h1>

        <p data-rise="" className="t-lead mt-5 max-w-[56ch] text-onbrand-soft [animation-delay:95ms]">
          kirX turns kitty into a multiplexer for AI coding agents: a glassy sidebar that knows who needs you, a command palette, Rex-style panes and named sessions. Nothing leaves your machine.
        </p>

        <div data-rise="" className="mt-7 flex w-full flex-col gap-4 [animation-delay:145ms] lg:flex-row lg:items-center lg:justify-between">
          <div className="flex flex-wrap items-center gap-3">
            <a href="#try" data-cta="" data-press="" className="inline-flex min-h-12 items-center justify-center gap-2 rounded-full px-6 text-[0.9375rem] font-semibold">
              Try it without installing
            </a>
            <DocLink
              data-press=""
              className="inline-flex min-h-12 items-center justify-center gap-2 rounded-full bg-white/6 px-6 text-[0.9375rem] font-semibold text-onbrand shadow-[inset_0_1px_0_rgb(255_255_255/0.12),0_0_0_1px_rgb(255_255_255/0.18)] transition-colors duration-150 hover:bg-white/12"
            >
              Read the docs
            </DocLink>
          </div>

          <div className="flex max-w-full items-center gap-2 rounded-full bg-[var(--code-bg)]/90 py-1.5 ps-4 pe-1.5 shadow-[inset_0_1px_0_rgb(255_255_255/0.08),0_0_0_1px_rgb(255_255_255/0.12)]">
            <code className="t-mono min-w-0 truncate text-[0.8125rem] text-[var(--stage-fg)]">
              <span className="text-pink" aria-hidden="true">$ </span>~/kittymux/tools/try-trial.sh
            </code>
            <CopyButton text={TRY_CMD} label="Copy trial" className="min-h-8 shrink-0 bg-white/10 px-3 text-xs text-onbrand hover:bg-white/16 sm:min-h-8" />
          </div>
        </div>
      </div>

      <div data-rise="" className="relative mx-auto mt-16 w-full max-w-[1220px] px-3 [animation-delay:190ms] sm:px-5 md:px-8 lg:mt-20">
        <Mascot priority width={114} className="absolute -top-[74px] end-6 z-0 hidden sm:block lg:end-10" />
        <Workspace className="relative z-10" />
      </div>
    </section>
  );
}

/** The trial command in the band's own voice, for the closing band. */
export function TryCommand({ className }: { className?: string }) {
  return (
    <div className={className}>
      <div className="flex flex-col gap-3 rounded-2xl bg-[var(--code-bg)] p-4 shadow-[inset_0_1px_0_rgb(255_255_255/0.08),0_0_0_1px_rgb(255_255_255/0.10)] sm:flex-row sm:items-center sm:justify-between sm:p-4 sm:ps-5">
        <pre className="t-mono min-w-0 flex-1 whitespace-pre-wrap text-[var(--code-fg)] [overflow-wrap:anywhere]"><code><span className="text-pink" aria-hidden="true">$ </span>{TRY_CMD}</code></pre>
        <CopyButton text={TRY_CMD} label="Copy trial" className="shrink-0 self-start bg-onbrand text-[var(--stage-bg)] sm:self-center" />
      </div>
    </div>
  );
}
