import { expect, it } from 'vitest';

import { formatBytes } from './attachmentLimits';

it.each([
  [1023, '1023 B'],
  [1023 * 1024, '1023 KB'],
  [1024 * 1024 - 1, '1.0 MB'],
  [5 * 1024 * 1024, '5 MB'],
])('writes %i bytes as %s, in the unit of the rounded size', (bytes, expected) => {
  expect(formatBytes(bytes)).toBe(expected);
});
