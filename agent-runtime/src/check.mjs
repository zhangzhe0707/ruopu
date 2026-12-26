import { collectVersions } from './versions.mjs'

const { core, versions, lockfile } = await collectVersions()
console.log(`dsh core: ${core ?? 'MISSING'} (lockfile: ${lockfile ?? 'n/a'})`)
for (const [name, version] of Object.entries(versions)) {
  console.log(`  ${name}: ${version ?? 'MISSING'}`)
}
process.exit(core ? 0 : 1)
