import { IconBug } from '@tabler/icons-react';
import { GitHubStars } from '../github-stars';
import { SponsorButton } from '../sponsor-button';
import { buttonVariants } from '../ui/button';
import { cn } from '@/lib/utils';
import { github, ISSUES_URL, REPO, stars } from '@/lib/links';

/** "3 days ago", "today": relative to the day the site was built, which is the day of the last push to main. */
export function sinceLabel(iso: string | null, now = Date.now()): string | null {
  if (!iso) return null;
  const days = Math.floor((now - Date.parse(iso)) / 86_400_000);
  if (Number.isNaN(days) || days < 0) return null;
  return days === 0 ? 'today' : days === 1 ? 'yesterday' : `${days} days ago`;
}

function Facts() {
  const n = (v: number | null, one: string, many: string) => (!v ? null : `${v.toLocaleString('en-US')} ${v === 1 ? one : many}`);
  const items = [n(github.stars, 'star', 'stars'), n(github.forks, 'fork', 'forks'), (github.issues === 0 ? 'no open issues' : n(github.issues, 'open issue', 'open issues')), github.pushed ? `last commit ${sinceLabel(github.pushed)}` : null, 'MIT license'].filter(Boolean) as string[];
  return (
    <ul aria-label="The project on GitHub" className="t-small mt-5 flex flex-wrap gap-2 text-mute">
      {items.map((t) => (
        <li key={t} className="tabular rounded-full bg-card-hi px-3 py-1 text-xs font-medium text-ink">{t}</li>
      ))}
    </ul>
  );
}

export function Support() {
  return (
    <section id="support" aria-labelledby="support-title" className="mx-auto w-full max-w-[1220px] px-5 py-16 md:px-8 lg:py-20">
      <div className="flex flex-col justify-between gap-4 lg:flex-row lg:items-end">
        <div>
          <h2 id="support-title" className="t-h2 max-w-[18ch]">Keep kirX going</h2>
          <p className="t-body mt-3 max-w-[54ch] text-mute">
            kirX is free and MIT-licensed, built and tested on one person’s daily Linux desktop. Every star, sponsor and bug report shapes what gets verified next.
          </p>
        </div>
        <Facts />
      </div>
      <ul className="mt-9 grid gap-4 md:grid-cols-3">
        <li className="tile flex flex-col items-start justify-between gap-5 rounded-[22px] p-6">
          <p className="t-small text-mute">A star is the quickest way to say it helped, and it helps other kitty users find kirX.</p>
          <GitHubStars repo={REPO} stargazersCount={stars} />
        </li>
        <li className="tile flex flex-col items-start justify-between gap-5 rounded-[22px] p-6">
          <p className="t-small text-mute">Sponsorship pays for the slow parts: checking each new agent CLI against real sessions and keeping the docs honest.</p>
          <SponsorButton label="Sponsor on GitHub" />
        </li>
        <li className="tile flex flex-col items-start justify-between gap-5 rounded-[22px] p-6">
          <p className="t-small text-mute">If an agent shows the wrong state, open an issue with what was on its screen. That is how markers get verified.</p>
          <a href={ISSUES_URL} target="_blank" rel="noopener" data-press="" className={cn(buttonVariants({ variant: 'outline', size: 'lg' }), 'raised min-h-11 gap-2 rounded-full px-4 sm:min-h-10')}>
            <IconBug aria-hidden="true" data-icon="inline-start" stroke={1.9} />
            Open an issue
          </a>
        </li>
      </ul>
    </section>
  );
}
