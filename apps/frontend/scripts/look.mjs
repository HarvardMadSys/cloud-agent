// `npm run look -- <folder>`: every screen `e2e/look.screens.ts` knows, as HTML and as a picture.
// What follows the folder goes to Playwright, such as `--grep settings`.
import { spawnSync } from 'node:child_process';
import { existsSync, mkdirSync, readdirSync } from 'node:fs';
import { availableParallelism } from 'node:os';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

const [folder, ...args] = process.argv.slice(2);
if (!folder || folder.startsWith('-')) {
  console.error('Usage: npm run look -- <folder> [Playwright arguments]');
  process.exit(2);
}
const out = path.resolve(process.env.INIT_CWD ?? '.', folder);
// Pages of an earlier look would stand in for screens that this one could not open.
if (existsSync(out) && readdirSync(out).length > 0) {
  console.error(`${out} is not empty.`);
  process.exit(2);
}
mkdirSync(out, { recursive: true });

const { status } = spawnSync(
  process.execPath,
  ['scripts/run-browser-tests.mjs', '--config=e2e/look.config.ts', ...args],
  {
    cwd: path.dirname(path.dirname(fileURLToPath(import.meta.url))),
    stdio: 'inherit',
    env: {
      CLOUD_AGENT_E2E_WORKERS: String(Math.max(1, Math.min(8, availableParallelism() - 1))),
      ...process.env,
      LOOK_OUT: out,
    },
  },
);
if (status !== 0) console.error(`The look is incomplete: ${out} lacks the screens that failed.`);
process.exitCode = status ?? 1;
