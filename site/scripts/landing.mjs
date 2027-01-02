// Exercise the prerendered page with real clicks and keys. No scripts are sent to a terminal.
import assert from 'node:assert/strict'
import puppeteer from 'puppeteer-core'
import { serve } from './_host.mjs'

const host = serve(process.argv[2])
let browser
try {
  browser = await puppeteer.launch({executablePath:process.env.CHROME || '/usr/bin/google-chrome-stable', args:['--no-sandbox']})
  for (const width of [1440, 768, 390, 320]) {
    const page = await browser.newPage()
    const errors = []
    page.on('pageerror', error => errors.push(String(error)))
    await page.setViewport({ width, height: 900 })
    await page.emulateMediaFeatures([{name:'prefers-reduced-motion',value:'reduce'}])
    await page.goto(host.origin, {waitUntil:'networkidle0'})
    const click = selector => page.click(selector)
    const text = selector => page.$eval(selector, el => el.textContent)
    const check = async (selector, pattern) => assert.match(await text(selector),pattern)
    await check('h1', /Six agents.*One needs you\./)
    const hero = '#workspace'
    const status = () => page.$eval('#workspace [data-task="snapshots"]', b => b.getAttribute('aria-label'))
    assert.match(await status(), /Needs you/)
    if (width >= 768) {
      const left = await page.$$eval('#workspace .task-title', els => els.map(e => e.getBoundingClientRect().x))
      assert.equal(left.length,8)
      assert.equal(new Set(left).size,1)
    } else {
      const centers = await page.$$eval('#workspace .tile', els => els.map(e => { const r = e.getBoundingClientRect(); return Math.round(r.x + r.width / 2) }))
      assert.equal(centers.length, 8)
      assert.ok(Math.max(...centers) - Math.min(...centers) <= 1, `phone rail tiles misaligned: ${centers}`)
    }
    const narrowCenters = await page.$$eval('#narrow .tile', els => els.map(e => { const r = e.getBoundingClientRect(); return Math.round(r.x + r.width / 2) }))
    assert.equal(narrowCenters.length, 6)
    assert.ok(Math.max(...narrowCenters) - Math.min(...narrowCenters) <= 1, `narrow rail tiles misaligned: ${narrowCenters}`)
    const jump = '#jump'
    await page.focus(jump)
    await page.keyboard.down('Control')
    await page.keyboard.down('Alt')
    await page.keyboard.press('KeyY')
    await page.keyboard.up('Alt')
    await page.keyboard.up('Control')
    await check(hero, /Do you want to proceed/)
    await click('#workspace [data-answer="yes"]')
    assert.match(await status(), /Working/)
    await click('#reset')
    await click(jump)
    await click('#workspace [data-answer="no"]')
    assert.doesNotMatch(await status(), /Needs you/)
    await click('#reset')
    await click('#workspace [data-task="filters"]')
    await check(hero, /Add query filters/)
    await click('#compact')
    await click('#compact')
    await click('#answer [data-answer="yes"]')
    await check('#answer', /Allowed/)
    await click('#answer [data-reset]')
    await click('#answer [data-answer="no"]')
    await check('#answer', /Denied/)
    await page.focus('#narrow [data-task="contrast"]')
    await check('#narrow .peek', /Check contrast/)
    await click('#undo-key')
    await check('#undo', /Still running/)
    await click('#undo [data-close]')
    await check('#undo', /Closed Add query filters/)
    await click('#remote [data-remote]')
    await check('#remote .pane', /buildbox/)
    await click('#usage [data-usage]')
    await check('#usage', /Weekly/)
    await click('a[href="#install"]')
    await page.waitForFunction(() => location.hash === '#install')
    await check('#install', /git clone https:\/\/github.com\/KitsuneKode\/kirx/)
    assert.doesNotMatch(await text('#install'), /curl |get-kirx/)
    assert.deepEqual(errors,[])
    console.log('landing interactions ok at',width)
    await page.close()
  }
} finally { await browser?.close(); host.stop() }
