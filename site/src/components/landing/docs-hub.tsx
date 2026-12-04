import { IconArrowRight } from '@tabler/icons-react';
import { DocLink } from '../doc-link';
import { SearchLauncher } from './search-launcher';

const HUB = [
  { slug: 'users/getting-started', title: 'Getting started', text: 'Try the demo, install, check, add hooks.' },
  { slug: 'users/coming-from-tmux-zellij-or-rex', title: 'Coming from tmux, zellij or Rex', text: 'What maps to what, and what does not carry over yet.' },
  { slug: 'users/shortcuts', title: 'Shortcuts', text: 'Every key, grouped by what it does.' },
  { slug: 'users/troubleshooting', title: 'Troubleshooting', text: 'A key does nothing? A tab says the wrong thing? Start here.' },
  { slug: 'users/cli-reference', title: 'CLI reference', text: 'Every kirX command and its options.' },
] as const;

export function DocsHub() {
  return (
    <section id="docs" aria-labelledby="docs-title" className="border-y border-line bg-card py-16 lg:py-22">
      <div className="mx-auto grid w-full max-w-[1220px] gap-10 px-5 md:px-8 lg:grid-cols-12">
        <div className="lg:col-span-5">
          <h2 id="docs-title" className="t-h2">Looking for something?</h2>
          <p className="t-body mt-3 max-w-[36ch] text-mute">Search every docs page, key chord and changelog release from here, or jump straight in.</p>
          <div className="mt-6"><SearchLauncher tone="page" /></div>
        </div>
        <ul className="divide-y divide-line border-y border-line lg:col-span-7">
          {HUB.map(({ slug, title, text }) => (
            <li key={slug} className="group relative py-4 transition-colors duration-150 first:pt-3 last:pb-3 has-[a:focus-visible]:outline has-[a:focus-visible]:outline-2 has-[a:focus-visible]:outline-offset-4 has-[a:focus-visible]:outline-ink">
              <div className="flex items-center justify-between gap-4">
                <div className="min-w-0">
                  <DocLink slug={slug} className="t-h3 !text-[1.125rem] inline-flex items-center gap-2 outline-2 outline-transparent after:absolute after:inset-0 group-hover:text-link focus-visible:outline-transparent">
                    {title}
                  </DocLink>
                  <span className="t-small mt-0.5 block text-mute">{text}</span>
                </div>
                <IconArrowRight aria-hidden="true" className="size-5 shrink-0 text-mute motion-safe:transition-transform motion-safe:duration-150 group-hover:translate-x-1 group-hover:text-link" stroke={1.75} />
              </div>
            </li>
          ))}
        </ul>
      </div>
    </section>
  );
}
