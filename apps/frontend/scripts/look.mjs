// `npm run look -- <folder>`: every screen `e2e/look.screens.ts` knows, as HTML and as a picture.
// What follows the folder goes to Playwright, such as `--grep settings`.
import { spawnSync } from 'node:child_process';
import { mkdirSync, readdirSync, statSync, writeFileSync } from 'node:fs';
import { availableParallelism } from 'node:os';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import { FINISHED } from './look-compare.mjs';

const [folder, ...args] = process.argv.slice(2);
if (!folder || folder.startsWith('-')) {
  console.error('Usage: npm run look -- <folder> [Playwright arguments]');
  process.exit(2);
}
const out = path.resolve(process.env.INIT_CWD ?? '.', folder);
const app = path.dirname(path.dirname(fileURLToPath(import.meta.url)));

/** What a build is made of. A file taken away changes the folder it was in. */
const sources = () => [
  ...['src', 'package.json', 'package-lock.json', 'tsconfig.json'],
  ...['next.config.js', 'postcss.config.js', 'tailwind.config.ts'],
  ...readdirSync(path.join(app, 'scripts'))
    .filter((file) => file.endsWith('-loader.js'))
    .map((file) => path.join('scripts', file)),
  ...readdirSync(path.join(app, 'src'), { recursive: true }).map((file) => path.join('src', file)),
];
if (process.env.CLOUD_AGENT_E2E_SKIP_BUILD === '1') {
  const build = statSync(path.join(app, '.next/BUILD_ID'), { throwIfNoEntry: false });
  const newer = sources().find(
    (file) => !build || statSync(path.join(app, file)).mtimeMs > build.mtimeMs,
  );
  if (newer) {
    console.error(`${newer} is newer than the last build: unset CLOUD_AGENT_E2E_SKIP_BUILD.`);
    process.exit(2);
  }
}

// Pages of another look would stand in for screens that this one could not open.
mkdirSync(path.dirname(out), { recursive: true });
try {
  mkdirSync(out);
} catch (error) {
  if (error.code !== 'EEXIST') throw error;
  console.error(`${out} exists already: name a new folder.`);
  process.exit(2);
}

const { status } = spawnSync(
  process.execPath,
  ['scripts/run-browser-tests.mjs', '--config=e2e/look.config.ts', ...args],
  {
    cwd: app,
    stdio: 'inherit',
    env: {
      CLOUD_AGENT_E2E_WORKERS: String(Math.max(1, Math.min(8, availableParallelism() - 1))),
      ...process.env,
      LOOK_OUT: out,
    },
  },
);
if (status === 0) writeFileSync(path.join(out, FINISHED), '');
else console.error(`The look is incomplete: ${out} lacks the screens that failed.`);
process.exitCode = status ?? 1;
