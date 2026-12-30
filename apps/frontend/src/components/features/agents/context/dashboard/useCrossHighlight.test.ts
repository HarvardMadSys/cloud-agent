import { expect, it } from 'vitest';
import { GLOBAL_CSS } from '@/design/tests/colorTestSupport';
import { PALETTE } from '@/design/colors/context';

it('has a rule for every category’s marks and row', () => {
  const listed = (attribute: string) =>
    [...GLOBAL_CSS.matchAll(/\.agent-context-parts\[data-lit='(\w+)'\] \[([\w-]+)='(\w+)'\]/g)]
      .filter(([, , name]) => name === attribute)
      .map(([, lit, , key]) => (lit === key ? key : `${lit} for ${key}`))
      .sort();
  const keys = Object.keys(PALETTE).sort();
  expect(listed('data-part')).toEqual(keys);
  expect(listed('data-part-row')).toEqual(keys);
});
