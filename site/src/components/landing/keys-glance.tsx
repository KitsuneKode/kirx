import { IconArrowRight } from '@tabler/icons-react';
import { Link } from '@tanstack/react-router';
import { featuredGroups } from '@/lib/facts';

/** Twelve keys in three groups rendered as physical 3D keycaps inside tactile cards. */
export function KeysGlance() {
  const groups = featuredGroups();
  return (
    <section aria-labelledby="keys" className="mx-auto w-full max-w-[1220px] px-5 py-16 md:px-8 lg:py-22">
      <div className="flex flex-wrap items-end justify-between gap-4">
        <div>
          <h2 id="keys" className="t-h2">The keys you will use</h2>
          <p className="t-body mt-2 max-w-[50ch] text-mute">Direct chords with zero prefix friction, checked against Hyprland defaults. Prefer a leader key? <code className="t-mono rounded bg-card-hi px-1.5 py-0.5 text-xs text-ink">--leader=ctrl+a</code> works too.</p>
        </div>
        <Link to="/keys" data-press="" className="raised group inline-flex min-h-11 items-center gap-2 rounded-full px-4 text-sm font-semibold text-ink">
          <span>All keys</span>
          <IconArrowRight aria-hidden="true" className="size-4 text-link motion-safe:transition-transform motion-safe:duration-150 group-hover:translate-x-0.5" stroke={2} />
        </Link>
      </div>
      <div className="mt-10 grid gap-4 md:grid-cols-3">
        {groups.map((g) => (
          <div key={g.title} className="tile rounded-[22px] p-6">
            <h3 className="t-h3">{g.title}</h3>
            <dl className="mt-5 flex flex-col gap-4">
              {g.rows.map((r) => (
                <div key={r.key} className="flex flex-col items-start gap-1.5 border-t border-line pt-3.5 first:border-t-0 first:pt-0">
                  <dt>
                    <kbd className="kbd-cap inline-block max-w-full [overflow-wrap:anywhere]">{r.key}</kbd>
                  </dt>
                  <dd className="t-small text-mute">{r.desc}</dd>
                </div>
              ))}
            </dl>
          </div>
        ))}
      </div>
    </section>
  );
}
