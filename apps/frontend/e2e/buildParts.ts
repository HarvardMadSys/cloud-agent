import { readFileSync } from 'node:fs';
import { join, resolve } from 'node:path';
import { gzipSync } from 'node:zlib';
import { type Page } from '@playwright/test';
import { expect } from './network-change';

// What the build that the specs run against puts in which file.

const BUILD = resolve(__dirname, '../.next');

function manifest<T>(name: string): T {
  return JSON.parse(readFileSync(join(BUILD, name), 'utf8')) as T;
}

const inApp = (page: string) => page.startsWith('/(agents)/');

/** The scripts of a page and of the layouts around it. */
function scripts(page: string): string[] {
  const { pages } = manifest<{ pages: Record<string, string[]> }>('app-build-manifest.json');
  const around = Object.keys(pages).filter(
    (entry) => entry.endsWith('/layout') && page.startsWith(entry.slice(0, -'layout'.length)),
  );
  const files = [...around, page].flatMap((entry) => pages[entry]);
  return [...new Set(files)].filter((file) => file.endsWith('.js'));
}

/** The script on every page that lists the files which load later. */
const isFileList = (file: string) => /\/webpack-[^/]*\.js$/.test(file);

/** In bytes, as they are sent. */
function sizeOf(files: string[]): number {
  const sent = files.map((file) => gzipSync(readFileSync(join(BUILD, file))).length);
  return sent.reduce((total, bytes) => total + bytes, 0);
}

/** What Next downloads with every page, for what stands in its place. The last is the app's own. */
const STAND_INS = ['/error', '/global-error', '/not-found', '/(agents)/error'];

/**
 * What a page downloads first, in bytes, without the list of files. The list alone is shorter in a
 * build without VS Code (`next.config.js`), so a page is as large there as on `dev`.
 */
export function firstLoad(page: string): number {
  const standIns = STAND_INS.filter((screen) => inApp(page) || !inApp(screen));
  const files = new Set([page, ...standIns].flatMap(scripts));
  return sizeOf([...files].filter((file) => !isFileList(file)));
}

export function fileList(): number {
  const files = scripts('/(agents)/page').filter(isFileList);
  expect(files).toHaveLength(1);
  return sizeOf(files);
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

/** Keeps the scripts that `waits` names from arriving until `release`. `refuse` fails them. */
async function holdScripts(page: Page, waits: (url: string) => boolean) {
  let release = () => {};
  const held = new Promise<void>((resolve) => (release = resolve));
  let refused = false;
  let caught = 0;
  let turnedAway = () => {};
  const refusal = new Promise<void>((resolve) => (turnedAway = resolve));
  await page.route('**/_next/static/chunks/**', async (route) => {
    if (!waits(decodeURIComponent(route.request().url()))) return route.fallback();
    if (refused) {
      turnedAway();
      return route.abort('internetdisconnected');
    }
    caught += 1;
    await held;
    return route.fallback();
  });
  // `refusal` resolves once a download has been refused. A page downloads parts by itself once
  // it is idle, which on a busy machine can come after a test has lifted the refusal.
  return { release, refuse: (next: boolean) => (refused = next), refusal, caught: () => caught };
}

export function holdParts(page: Page, names: string[]) {
  const files = names.flatMap((name) => part(name));
  return holdScripts(page, (url) => files.some((file) => url.endsWith(file)));
}

/** Holds every script that `opened` does not ask for as it opens. */
export function holdTheRest(page: Page, opened: string) {
  const files = [opened, ...STAND_INS].flatMap(scripts);
  return holdScripts(page, (url) => !files.some((file) => url.endsWith(file)));
}
