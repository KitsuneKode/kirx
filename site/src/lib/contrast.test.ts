import { describe, expect, test } from 'bun:test'
import { readFileSync } from 'node:fs'
import { contrast, readTokens } from './contrast'

const css = readFileSync(new URL('../styles/tokens.css', import.meta.url), 'utf8')

// [foreground, background, minimum ratio, what it is]
const PAIRS: [string, string, number, string][] = [
  ['--fg', '--bg', 4.5, 'body text on the page'],
  ['--muted', '--bg', 4.5, 'secondary text on the page'],
  ['--fg', '--surface', 4.5, 'text on a card'],
  ['--muted', '--surface', 4.5, 'secondary text on a card'],
  ['--muted', '--surface-hi', 4.5, 'secondary text on a raised card'],
  ['--link', '--bg', 4.5, 'links on the page'],
  ['--link', '--surface', 4.5, 'links on a card'],
  ['--link', '--surface-hi', 4.5, 'links on a raised card'],
  ['--on-brand', '--brand', 4.5, 'text on the brand field'],
  ['--on-brand-soft', '--brand', 4.5, 'secondary text on the brand field'],
  ['--brand', '--on-brand', 4.5, 'brand-coloured text on a cream button'],
  ['--on-pink', '--pink', 4.5, 'text on a pink button'],
  ['--link', '--code-bg', 3, 'a link-coloured mark on code'],
  ['--code-fg', '--code-bg', 4.5, 'code'],
  ['--stage-fg', '--stage-glass', 4.5, 'text in the hero stage'],
  ['--stage-muted', '--stage-glass', 4.5, 'secondary text in the hero stage'],
  ['--stage-muted', '--stage-row', 4.5, 'secondary text on a stage row'],
  ['--st-working', '--stage-row', 4.5, 'a working label on a stage row'],
  ['--st-waiting', '--stage-row', 4.5, 'a needs-you label on a stage row'],
  ['--st-failed', '--stage-row', 4.5, 'a failure on a stage row'],
  ['--st-done', '--stage-row', 4.5, 'a finished label on a stage row'],
  ['--on-brand', '--stage-bg', 4.5, 'hero text on the night stage'],
]

describe('theme contrast', () => {
  for (const selector of [':root', '.dark'] as const) {
    const tokens = readTokens(css, selector)
    test(`${selector} defines every token the pairs use`, () => {
      for (const [fg, bg] of PAIRS) {
        expect(tokens[fg], `${selector} ${fg}`).toBeDefined()
        expect(tokens[bg], `${selector} ${bg}`).toBeDefined()
      }
    })
    for (const [fg, bg, min, what] of PAIRS) {
      test(`${selector}: ${what} (${fg} on ${bg}) is at least ${min}:1`, () => {
        expect(contrast(tokens[fg], tokens[bg])).toBeGreaterThanOrEqual(min)
      })
    }
  }
  test('an unknown selector reads as empty, not as the other theme', () => {
    expect(readTokens(css, '.nope' as never)).toEqual({})
  })
})
