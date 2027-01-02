import { expect, test } from 'bun:test'
import { facts } from './facts'

test('the facts are not empty and every row has words', () => {
  expect(facts.chords).toBe(facts.keys.reduce((n, s) => n + s.rows.length, 0))
  expect(facts.chords).toBeGreaterThan(50)
  for (const s of facts.keys) {
    for (const r of s.rows) {
      expect(r.desc.trim().length, `${r.key} has no description`).toBeGreaterThan(2)
    }
  }
})
