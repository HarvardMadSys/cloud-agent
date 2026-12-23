import { readFileSync } from 'node:fs';
import { join } from 'node:path';
import { expect, it } from 'vitest';
import { PALETTE } from './palette';

const CSS = readFileSync(join(process.cwd(), 'src/styles/globals.css'), 'utf8');

it('has a rule for every category’s marks and row', () => {
  const listed = (attribute: string) =>
    [...CSS.matchAll(/\.agent-context-parts\[data-lit='(\w+)'\] \[([\w-]+)='(\w+)'\]/g)]
      .filter(([, , name]) => name === attribute)
      .map(([, lit, , key]) => (lit === key ? key : `${lit} for ${key}`))
      .sort();
  const keys = Object.keys(PALETTE).sort();
  expect(listed('data-part')).toEqual(keys);
  expect(listed('data-part-row')).toEqual(keys);
});
