import { gitConfig } from './shared'

export const SITE_NAME = 'kirX'
/** The former name, still kept as the `kittymux` CLI alias: search engines and people who knew it should find the same thing. */
export const FORMER_NAME = 'kittymux'
export const KEYWORDS = ['kitty terminal multiplexer', 'tmux alternative for Linux', 'Rex terminal Linux', 'AI coding agents terminal', 'zellij alternative', 'Claude Code terminal', 'kitty sidebar']
export const REPO_URL = `https://github.com/${gitConfig.user}/${gitConfig.repo}`
/** Social preview, 1200x630 (scripts/og.mjs draws it from the site's own screenshots). */
export const OG_IMAGE = { path: '/og.png', width: 1200, height: 630, alt: 'kirX, formerly kittymux: a pink and cream kitten beside the name and the line the agent-aware terminal workspace for Linux, over a kirX sidebar and command palette.' }

/**
 * The public address of the site, from VITE_SITE_URL at build time (for example https://example.org). Unset means "not deployed yet": the pages then carry no canonical URL,
 * no absolute image URL and no sitemap, rather than a made-up address that search engines would trust.
 */
export function siteUrl(env: string | undefined = import.meta.env?.VITE_SITE_URL): string {
  if (!env) return ''
  try {
    const u = new URL(env)
    if (u.protocol !== 'https:' && u.hostname !== 'localhost') return ''
    return u.origin + u.pathname.replace(/\/+$/, '')
  } catch {
    return ''
  }
}

export function absolute(path: string, base: string = siteUrl()): string {
  if (!base) return ''
  return base + (path === '/' ? '/' : path.replace(/\/+$/, ''))
}

type Meta = Record<string, string>
export type Head = { meta: Meta[]; links: Record<string, string>[]; scripts: { type: string; children: string }[] }

export type PageHeadInput = { title: string; description: string; path: string; type?: 'website' | 'article'; base?: string; ldJson?: object[] }

/** Everything a page says about itself to a search engine or a link preview. `title` is the full title as shown. */
export function pageHead({ title, description, path, type = 'website', base = siteUrl(), ldJson = [] }: PageHeadInput): Head {
  const url = absolute(path, base)
  const image = absolute(OG_IMAGE.path, base)
  const meta: Meta[] = [
    { title },
    { name: 'description', content: description },
    { property: 'og:site_name', content: SITE_NAME },
    { property: 'og:locale', content: 'en' },
    { property: 'og:type', content: type },
    { property: 'og:title', content: title },
    { property: 'og:description', content: description },
    { name: 'twitter:card', content: image ? 'summary_large_image' : 'summary' },
    { name: 'twitter:title', content: title },
    { name: 'twitter:description', content: description },
  ]
  if (url) meta.push({ property: 'og:url', content: url })
  if (image) meta.push({ property: 'og:image', content: image }, { property: 'og:image:width', content: String(OG_IMAGE.width) }, { property: 'og:image:height', content: String(OG_IMAGE.height) }, { property: 'og:image:alt', content: OG_IMAGE.alt }, { name: 'twitter:image', content: image })
  const links = url ? [{ rel: 'canonical', href: url }] : []
  // "<" is escaped so no string in the data can close the script element
  const scripts = ldJson.map((o) => ({ type: 'application/ld+json', children: JSON.stringify(o).replace(/</g, '\\u003c') }))
  return { meta, links, scripts }
}

export function softwareLd(base: string = siteUrl()) {
  return {
    '@context': 'https://schema.org',
    '@type': 'SoftwareApplication',
    name: SITE_NAME,
    alternateName: FORMER_NAME,
    description: 'An agent-aware terminal workspace for Linux, built on kitty: a sidebar that shows which AI coding agent is working, waiting or done, a command palette, Rex-style panes, named sessions with restore, usage cards and notifications. A tmux and zellij alternative for the terminal in front of you.',
    applicationCategory: 'DeveloperApplication',
    applicationSubCategory: 'Terminal multiplexer',
    operatingSystem: 'Linux',
    keywords: KEYWORDS.join(', '),
    softwareRequirements: 'kitty 0.48 or newer, python3, jq, fzf, git',
    downloadUrl: REPO_URL,
    installUrl: REPO_URL + '#install-in-30-seconds',
    featureList: ['Agent-aware sidebar with working, needs-you, limited and done states', 'Command palette', 'Rex-style panes with headers and split focus', 'Sessions with generated names, save and restore', 'Usage and Settings cards', 'Desktop notifications and an inbox that never move focus'],
    author: { '@type': 'Person', name: 'KitsuneKode', url: 'https://github.com/KitsuneKode' },
    license: 'https://opensource.org/license/mit',
    isAccessibleForFree: true,
    offers: { '@type': 'Offer', price: '0', priceCurrency: 'USD' },
    codeRepository: REPO_URL,
    ...(base ? { url: base + '/' } : {}),
  }
}

export function faqLd(items: readonly (readonly [string, string])[]) {
  return {
    '@context': 'https://schema.org',
    '@type': 'FAQPage',
    mainEntity: items.map(([q, a]) => ({ '@type': 'Question', name: q, acceptedAnswer: { '@type': 'Answer', text: a } })),
  }
}

/** Breadcrumbs for a docs page: Docs > Section > Page. Absolute URLs are required, so none are made without a site URL. */
export function breadcrumbLd(trail: { name: string; path: string }[], base: string = siteUrl()) {
  if (!base) return null
  return {
    '@context': 'https://schema.org',
    '@type': 'BreadcrumbList',
    itemListElement: trail.map((t, i) => ({ '@type': 'ListItem', position: i + 1, name: t.name, item: absolute(t.path, base) })),
  }
}
