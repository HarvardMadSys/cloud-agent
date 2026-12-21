import { readdirSync } from 'node:fs';
import path from 'node:path';

import { describe, expect, it } from 'vitest';

import { AGENTS_GROUP_PAGES, isUnknownTaskAddress } from './taskAddress';

describe('an address the task page cannot serve', () => {
  it('is a single segment that is neither a task id nor another page', () => {
    expect(isUnknownTaskAddress('/this-page-does-not-exist')).toBe(true);
    expect(isUnknownTaskAddress('/pricing')).toBe(true);
    // Close to a task id, but no task has it.
    expect(isUnknownTaskAddress('/ajob_')).toBe(true);
    expect(isUnknownTaskAddress('/ajob_XYZ')).toBe(true);
    expect(isUnknownTaskAddress('/job-1')).toBe(true);
  });

  it('leaves a task, the home page and the group’s other pages alone', () => {
    expect(isUnknownTaskAddress('/ajob_0123456789abcdef')).toBe(false);
    expect(isUnknownTaskAddress('/')).toBe(false);
    for (const page of AGENTS_GROUP_PAGES) expect(isUnknownTaskAddress(`/${page}`)).toBe(false);
  });

  it('leaves deeper addresses to Next, which already answers them with not found', () => {
    expect(isUnknownTaskAddress('/settings/nothing-here')).toBe(false);
    expect(isUnknownTaskAddress('/nothing/here')).toBe(false);
  });

  it('knows every one-segment page of the (agents) group', () => {
    const group = path.resolve(__dirname, '../../../app/(agents)');
    const pages = readdirSync(group, { withFileTypes: true })
      .filter((entry) => entry.isDirectory() && !entry.name.startsWith('['))
      .map((entry) => entry.name)
      .sort();
    expect([...AGENTS_GROUP_PAGES].sort()).toEqual(pages);
  });
});
