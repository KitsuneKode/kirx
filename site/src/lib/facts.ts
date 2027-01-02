import raw from '../generated/facts.json'

export type KeyRow = { key: string; desc: string }
export type Facts = {
  version: string
  keys: { section: string; rows: KeyRow[] }[]
  chords: number
  agents: { id: string; name: string; resumable: boolean }[]
  states: { id: string; glyph: string; title: string; meaning: string }[]
  features: { id: string; default: boolean; live: boolean; summary: string }[]
}
export const facts = raw as Facts
