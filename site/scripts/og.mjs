// bun scripts/og.mjs: draws public/og.png (1200x630), the link-preview card, in headless Chrome
// from the Sidelong Damson field, the kirX lockup and the product's own rendered tiles.
import { readFileSync, writeFileSync } from 'node:fs'
import puppeteer from 'puppeteer-core'

const CHROME = process.env.CHROME ?? '/usr/bin/google-chrome-stable'
const here = (p) => new URL(p, import.meta.url)
const b64 = (p) => readFileSync(here(p)).toString('base64')
const font = (file) => `url(data:font/woff2;base64,${b64(`../node_modules/@fontsource-variable/${file}`)}) format('woff2')`
const tile = (n) => `data:image/png;base64,${b64(`../public/brand/tiles/${n}.png`)}`
const lockup = readFileSync(here('../public/brand/lockup.svg'), 'utf8')
const waves = readFileSync(here('../public/brand/sidelong.svg'), 'utf8')

const html = `<!doctype html><html><head><meta charset="utf-8"><style>
@font-face { font-family: Sans; src: ${font('geist/files/geist-latin-wght-normal.woff2')}; font-weight: 100 900; }
@font-face { font-family: Mono; src: ${font('jetbrains-mono/files/jetbrains-mono-latin-wght-normal.woff2')}; font-weight: 100 800; }
* { margin: 0; box-sizing: border-box; }
body { width: 1200px; height: 630px; overflow: hidden; background: #501F48; color: #FFF6FA; font-family: Sans; position: relative; }
.waves { position: absolute; inset: auto 0 0; width: 100%; height: 68%; opacity: 0.95; }
.waves svg { width: 100%; height: 100%; display: block; }
.wrap { position: relative; z-index: 1; display: grid; grid-template-columns: 1.15fr 0.85fr; align-items: center; gap: 44px; height: 100%; padding: 44px 68px 72px; }
.logo { width: 124px; color: #FFF6FA; margin-bottom: 30px; }
.logo svg { width: 100%; height: auto; display: block; }
h1 { font-weight: 580; font-size: 74px; line-height: 0.99; letter-spacing: -0.052em; }
h1 span { color: #FFBCE4; }
.sub { font-size: 23px; line-height: 1.42; color: #F6E2EE; margin-top: 26px; max-width: 24ch; font-weight: 430; }
.card { background: #0A0D11; color: #DCE0E5; border-radius: 20px; padding: 18px 16px; border: 1px solid #30363e; box-shadow: 0 36px 64px -18px #1a041899, 0 8px 18px #12021044; }
.grp { font-size: 15px; font-weight: 570; color: #A0A6AE; padding: 12px 12px 6px; }
.grp:first-child { padding-top: 4px; }
.row { display: flex; align-items: center; gap: 13px; padding: 11px 12px; border-radius: 12px; font-size: 18px; }
.row.on { background: #20252D; }
.row img { width: 28px; height: 28px; border-radius: 7px; flex: none; }
.row .t { font-weight: 500; white-space: nowrap; }
.row.wait .t { font-weight: 600; color: #FFF6FA; }
.row .d { color: #A0A6AE; font-size: 15px; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.mark { margin-left: auto; font-weight: 700; width: 16px; text-align: center; color: #A0A6AE; flex: none; }
.dot { display: inline-block; width: 10px; height: 10px; border-radius: 50%; background: #61AEFF; }
.done { color: #7CE48E; }
.err { color: #FF9189; }
</style></head><body>
<div class="waves">${waves}</div>
<div class="wrap">
  <div>
    <div class="logo">${lockup}</div>
    <h1>Six agents.<br><span>One needs you.</span></h1>
    <p class="sub">A workspace for coding agents in kitty on Linux.</p>
  </div>
  <div class="card">
    <div class="grp">orchard</div>
    <div class="row on"><img src="${tile('codex')}"><span class="t">Fix empty search</span><span class="mark">⋯</span></div>
    <div class="row wait"><img src="${tile('claude')}"><span class="t">Snapshots</span><span class="d">Run bun test -u?</span><span class="mark"><i class="dot"></i></span></div>
    <div class="row"><img src="${tile('googlegemini')}"><span class="t">Check contrast</span><span class="mark done">✓</span></div>
    <div class="grp">api</div>
    <div class="row"><img src="${tile('cursor')}"><span class="t">Add query filters</span><span class="mark">⋯</span></div>
    <div class="row"><img src="${tile('claude')}"><span class="t">Retry imports</span><span class="d">Build failed</span><span class="mark err">!</span></div>
    <div class="row"><img src="${tile('opencode')}"><span class="t">Review the schema</span><span class="mark done">✓</span></div>
  </div>
</div>
</body></html>`

const browser = await puppeteer.launch({ executablePath: CHROME, headless: 'new', args: ['--no-sandbox'] })
try {
  const page = await browser.newPage()
  await page.setViewport({ width: 1200, height: 630 })
  await page.setContent(html, { waitUntil: 'load' })
  await page.evaluate(() => document.fonts.ready)
  writeFileSync(here('../public/og.png'), await page.screenshot({ type: 'png' }))
  console.log('wrote public/og.png')
} finally { await browser.close() }
