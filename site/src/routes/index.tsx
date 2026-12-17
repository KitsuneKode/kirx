import { createFileRoute } from '@tanstack/react-router';
import { ThemeProvider } from 'next-themes';
import { AgentRow } from '@/components/landing/agent-row';
import { Bento } from '@/components/landing/bento';
import { Compare } from '@/components/landing/compare';
import { DocsHub } from '@/components/landing/docs-hub';
import { FAQ, Faq } from '@/components/landing/faq';
import { FinalCta } from '@/components/landing/final-cta';
import { Hero, LandingHeader } from '@/components/landing/hero';
import { HowItKnows } from '@/components/landing/how-it-knows';
import { Install } from '@/components/landing/install';
import { KeysGlance } from '@/components/landing/keys-glance';
import { Support } from '@/components/landing/support';
import { SiteFooter } from '@/components/site-footer';
import { THEME_PROPS } from '@/lib/theme-props';
import { faqLd, pageHead, softwareLd } from '@/lib/seo';

const TITLE = 'kirX: the agent-aware kitty terminal multiplexer';
const DESCRIPTION = 'kirX turns kitty into a Linux workspace for AI coding agents. See who needs you in the sidebar and use the command palette to switch tabs or start an agent.';

export const Route = createFileRoute('/')({
  head: () => pageHead({ title: TITLE, description: DESCRIPTION, path: '/', ldJson: [softwareLd(), faqLd(FAQ)] }),
  component: Home,
});

function Home() {
  return (
    <ThemeProvider {...THEME_PROPS}>
    <div className="relative min-h-[100dvh] bg-page text-ink">
      <a href="#main" className="sr-only focus:not-sr-only focus:fixed focus:start-4 focus:top-4 focus:z-50 focus:rounded-md focus:bg-ink focus:px-4 focus:py-2 focus:text-page">Skip to content</a>
      {/* the header floats over the night band (outside <main>, so "Skip to content" skips it); the band leaves it room */}
      <LandingHeader />
      <main id="main">
      <div className="night dark pt-20">
        <Hero />
      </div>
      <AgentRow />
      <Bento />
      <Compare />
      <Install />
      <HowItKnows />
      <KeysGlance />
      <DocsHub />
      <Faq />
      <Support />
      <FinalCta />
      </main>
      <SiteFooter themeToggle />
    </div>
    </ThemeProvider>
  );
}
