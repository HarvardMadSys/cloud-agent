import { readFileSync } from 'node:fs';
import { join, resolve } from 'node:path';
import { gzipSync } from 'node:zlib';
import { expect } from './network-change';

// What the build that the specs run against puts in which file.

const BUILD = resolve(__dirname, '../.next');

function manifest<T>(name: string): T {
  return JSON.parse(readFileSync(join(BUILD, name), 'utf8')) as T;
}

/** The scripts of a page and of the layouts around it. */
function scripts(page: string): string[] {
  const { pages } = manifest<{ pages: Record<string, string[]> }>('app-build-manifest.json');
  const files = ['/layout', '/(agents)/layout', page].flatMap((entry) => pages[entry]);
  return [...new Set(files)].filter((file) => file.endsWith('.js'));
}

/**
 * What VS Code's files add to the script that lists every file. A build without them
 * (`next.config.js`) counts it all the same, or a pull request could pass a limit that `dev` fails.
 */
const VSCODE_LISTED = process.env.CLOUD_AGENT_BUILD_WITHOUT_VSCODE === '1' ? 216 : 0;

/** In bytes, as they are sent. */
export function firstLoad(page: string): number {
  const sent = scripts(page).map((file) => gzipSync(readFileSync(join(BUILD, file))).length);
  return sent.reduce((total, bytes) => total + bytes, VSCODE_LISTED);
}

/**
 * The scripts of a part loaded on its own, without those that `/` has anyway. A part that several
 * files import lists for each `importer` what the pages with that file still lack.
 */
export function part(name: string, importer = ''): string[] {
  const parts = manifest<Record<string, { files: string[] }>>('react-loadable-manifest.json');
  const shared = scripts('/(agents)/page');
  const files = Object.entries(parts)
    .filter(([id]) => id.startsWith(importer) && id.endsWith(`/${name}`))
    .flatMap(([, { files }]) => files)
    .filter((file) => file.endsWith('.js') && !shared.includes(file));
  expect(files.length).toBeGreaterThan(0);
  return [...new Set(files)];
}
