import { createFileRoute, Link } from '@tanstack/react-router';
import { ThemeProvider, useTheme } from 'next-themes';
import { IconMoon, IconSun, IconArrowUpRight } from '@tabler/icons-react';
import { DocLink } from '@/components/doc-link';
import { Logo } from '@/components/logo';
import { Workspace } from '@/components/landing/workspace';
import { Demos } from '@/components/landing/demos';
import { Clips } from '@/components/landing/clips';
import { FAQ, Faq } from '@/components/landing/faq';
import { Install } from '@/components/landing/install';
import { THEME_PROPS } from '@/lib/theme-props';
import { REPO_URL, faqLd, pageHead, softwareLd } from '@/lib/seo';
import { SPONSOR_URL } from '@/lib/links';

export const Route = createFileRoute('/')({
  head: () => pageHead({
    title: 'kirX — a workspace for coding agents in kitty on Linux',
    description: 'Turn kitty into a Linux workspace for coding agents. Try the sidebar, jump to a waiting agent and answer its question in a live demo.',
    path: '/', ldJson: [softwareLd(), faqLd(FAQ)],
  }),
  component: Home,
});

function Header() {
  const { resolvedTheme, setTheme } = useTheme();
  return <header className="bounds">
    <a href="/" aria-label="kirX home"><Logo/></a>
    <nav aria-label="Primary">
      <DocLink>Docs</DocLink>
      <a href={REPO_URL}>GitHub <IconArrowUpRight aria-hidden="true" size={16}/></a>
      <button type="button" className="change-theme" onClick={() => setTheme(resolvedTheme === 'dark' ? 'light' : 'dark')}>
        <span className="dark:hidden"><IconMoon size={19} aria-hidden="true"/><span className="sr-only">Use dark theme</span></span>
        <span className="hidden dark:block"><IconSun size={19} aria-hidden="true"/><span className="sr-only">Use light theme</span></span>
      </button>
    </nav>
  </header>;
}

function Home() {
  return <ThemeProvider {...THEME_PROPS}>
    <div className="kx">
      <a href="#main" className="sr-only focus:not-sr-only focus:absolute focus:z-50 focus:bg-page focus:p-3">Skip to content</a>
      <Header/>
      <main id="main">
        <section className="opening" aria-labelledby="title">
          <div className="bounds">
            <div className="intro">
              <h1 id="title">Six agents.<br/><span>One needs you.</span></h1>
              <div><p>kirX turns the kitty terminal you already use on Linux into a workspace for coding agents.</p>
                <a className="install-link" href="#install">Install from source</a></div>
            </div>
            <Workspace/>
          </div>
        </section>
        <Demos/>
        <Clips/>
        <Install/>
        <Faq/>
      </main>
      <footer id="support">
        <div className="bounds">
          <div className="closing"><h2>Back to your pane.</h2><a href="#install" className="install-link">Install from source</a></div>
          <nav aria-label="Footer">
            <a href="/" aria-label="kirX home"><Logo size={25}/></a>
            <DocLink>Read the docs</DocLink><Link to="/keys">Keys</Link><Link to="/changelog">Changelog</Link>
            <a href={REPO_URL}>GitHub <IconArrowUpRight aria-hidden="true" size={15}/></a><a href={SPONSOR_URL}>Sponsor</a>
            <DocLink slug="users/privacy-and-security">Privacy</DocLink>
          </nav>
        </div>
      </footer>
    </div>
  </ThemeProvider>;
}
