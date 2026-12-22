import { readdirSync, readFileSync } from 'node:fs';
import { join } from 'node:path';
import { describe, expect, it } from 'vitest';

const APP = join(process.cwd(), 'src/app');

/** A module that only the server can run, or a read made there. */
const READS = /from ['"](?:[^'"]*\.server|server-only|next\/headers)['"]|\bfetch\(/;

function serverReaders(): string[] {
  return readdirSync(APP, { recursive: true, encoding: 'utf8' })
    .filter((file) => /(?:^|\/)(?:page|layout|template|default)\.tsx$/.test(file))
    .filter((file) => {
      const source = readFileSync(join(APP, file), 'utf8');
      return !/^['"]use client['"]/m.test(source) && READS.test(source);
    })
    .sort();
}

describe('routes that read on the server', () => {
  // The browser's router shows a payload again for five minutes (`staleTimes` in `next.config.js`).
  // A route added here has to say how its reader sees a newer answer, and never another account's:
  // the root layout is not asked for again on a navigation, and its facts count for one page load;
  // `/login` reads its answer again in the browser (`useAuthConfig`).
  it('are the root layout and /login, and none of the signed-in pages', () => {
    expect(serverReaders()).toEqual(['layout.tsx', 'login/page.tsx']);
  });
});
