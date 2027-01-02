// CHANGELOG.md with the notes in changes/ -> src/generated/CHANGELOG.md (read raw by the /changelog route). Refuses an empty or release-less file.
import { mkdirSync, writeFileSync } from 'node:fs'
import { join } from 'node:path'
import { fileURLToPath } from 'node:url'
import { spawnSync } from 'node:child_process'

const repo = fileURLToPath(new URL('../..', import.meta.url))
const run = spawnSync('python3', [join(repo, 'tools/change_notes.py'), 'preview'], { encoding: 'utf8' })
if (run.status !== 0) { console.error(`gen-changelog: tools/change_notes.py failed\n${run.stderr}`); process.exit(1) }
if (!/^## /m.test(run.stdout)) { console.error('gen-changelog: CHANGELOG.md has no "## " release heading'); process.exit(1) }
const out = join(repo, 'site/src/generated/CHANGELOG.md')
mkdirSync(join(out, '..'), { recursive: true })
writeFileSync(out, run.stdout)
console.log('changelog: joined with the unreleased notes')
