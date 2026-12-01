// bun scripts/og.mjs: draws public/og.png (1200x630), the link-preview card, in headless Chrome from the site's own fonts, tokens and mascot.
// The night field and the glass sidebar row are the hero's look; the words are the product's name, its old name and one line.
import { readFileSync, writeFileSync } from 'node:fs'
import puppeteer from 'puppeteer-core'

const CHROME = process.env.CHROME ?? '/usr/bin/google-chrome-stable'
const here = (p) => new URL(p, import.meta.url)
const b64 = (p) => readFileSync(here(p)).toString('base64')
const font = (file) => `url(data:font/woff2;base64,${b64(`../node_modules/@fontsource-variable/${file}`)}) format('woff2')`
const mascot = `data:image/webp;base64,${b64('../public/brand/mascot-cutout.webp')}`
const mark = (n) => `data:image/svg+xml;base64,${Buffer.from(readFileSync(here(`../public/brand/marks/${n}.svg`), 'utf8')).toString('base64')}`

const html = `<!doctype html><html><head><meta charset="utf-8"><style>
@font-face { font-family: Disp; src: ${font('bricolage-grotesque/files/bricolage-grotesque-latin-wght-normal.woff2')}; font-weight: 200 800; }
@font-face { font-family: Sans; src: ${font('geist/files/geist-latin-wght-normal.woff2')}; font-weight: 100 900; }
@font-face { font-family: Mono; src: ${font('jetbrains-mono/files/jetbrains-mono-latin-wght-normal.woff2')}; font-weight: 100 800; }
* { margin: 0; box-sizing: border-box; }
body { width: 1200px; height: 630px; overflow: hidden; background: #070B14; color: #F8F3EA; font-family: Sans; position: relative; }
.glow { position: absolute; inset: 0; background: radial-gradient(45% 55% at 78% 40%, rgb(70 104 160 / .6), transparent 70%), radial-gradient(30% 40% at 12% 15%, rgb(251 76 116 / .2), transparent 72%); }
.dots { position: absolute; inset: 0; background-image: radial-gradient(rgb(255 255 255 / .08) 1px, transparent 1.3px); background-size: 22px 22px; -webkit-mask-image: radial-gradient(70% 70% at 60% 40%, #000 30%, transparent 85%); }
.copy { position: absolute; left: 80px; top: 92px; width: 640px; }
.word { font-family: Mono; font-weight: 800; font-size: 132px; letter-spacing: -0.04em; line-height: 1; }
.line { font-family: Disp; font-weight: 700; font-size: 46px; line-height: 1.08; letter-spacing: -0.025em; margin-top: 30px; }
.sub { font-size: 24px; color: #D3DEEE; margin-top: 22px; }
.card { position: absolute; right: 70px; top: 120px; width: 380px; padding: 14px; border-radius: 22px; background: linear-gradient(180deg, rgb(255 255 255 / .07), rgb(255 255 255 / .02)), #0F1626; box-shadow: inset 0 1px 0 rgb(255 255 255 / .1), inset 0 0 0 1px rgb(255 255 255 / .08), 0 40px 80px -30px #000; }
.g { color: #98A3B8; font-size: 16px; padding: 8px 10px 6px; display: flex; justify-content: space-between; }
.c { width: 22px; height: 22px; border-radius: 99px; box-shadow: inset 0 0 0 2px currentColor; display: grid; place-items: center; font-size: 13px; font-weight: 700; }
.row { display: flex; align-items: center; gap: 14px; padding: 11px 12px; border-radius: 14px; }
.on { background: #22192A; box-shadow: inset 0 0 0 1.5px rgb(251 76 116 / .6); }
.m { width: 40px; height: 40px; border-radius: 99px; display: grid; place-items: center; background: rgb(255 255 255 / .06); box-shadow: inset 0 0 0 1.5px rgb(255 255 255 / .12); }
.m i { width: 21px; height: 21px; background: #E9EDF5; -webkit-mask-size: contain; -webkit-mask-repeat: no-repeat; -webkit-mask-position: center; }
.t { font-weight: 600; font-size: 20px; } .s { font-size: 16px; }
.kit { position: absolute; right: 120px; top: 4px; width: 150px; }
</style></head><body><div class="glow"></div><div class="dots"></div>
<div class="copy"><div class="word">kirX</div><div class="line">The agent-aware terminal workspace for Linux.</div><div class="sub">Formerly kittymux. Built on kitty. Free and MIT.</div></div>
<img class="kit" src="${mascot}">
<div class="card">
 <div class="g" style="color:#F4B860"><span style="color:#98A3B8">Needs you</span><span class="c">1</span></div>
 <div class="row on"><span class="m" style="box-shadow: inset 0 0 0 2px #F4B860"><i style="-webkit-mask-image:url(${mark('claude')})"></i></span><span><div class="t">migrate auth</div><div class="s" style="color:#F4B860">Needs you · 4m</div></span></div>
 <div class="g" style="color:#7AB0FF"><span style="color:#98A3B8">Working</span><span class="c">2</span></div>
 <div class="row"><span class="m"><i style="-webkit-mask-image:url(${mark('openai')})"></i></span><span><div class="t">port the bar</div><div class="s" style="color:#7AB0FF">Working · 12m</div></span></div>
 <div class="row"><span class="m"><i style="-webkit-mask-image:url(${mark('googlegemini')})"></i></span><span><div class="t">licence audit</div><div class="s" style="color:#7AB0FF">Working · 3m</div></span></div>
 <div class="g" style="color:#74D49E"><span style="color:#98A3B8">Finished</span><span class="c">1</span></div>
 <div class="row"><span class="m"><i style="-webkit-mask-image:url(${mark('opencode')})"></i></span><span><div class="t">release notes</div><div class="s" style="color:#74D49E">Finished</div></span></div>
</div></body></html>`

const browser = await puppeteer.launch({ executablePath: CHROME, headless: 'new', args: ['--no-sandbox'] })
try {
  const page = await browser.newPage()
  await page.setViewport({ width: 1200, height: 630 })
  await page.setContent(html, { waitUntil: 'load' })
  await page.evaluate(() => document.fonts.ready)
  writeFileSync(here('../public/og.png'), await page.screenshot({ type: 'png' }))
  console.log('wrote public/og.png')
} finally { await browser.close() }
