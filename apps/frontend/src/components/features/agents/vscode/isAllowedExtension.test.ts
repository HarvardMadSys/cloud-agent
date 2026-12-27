import { expect, it } from 'vitest';

import { isAllowedExtension } from './isAllowedExtension';

it.each([
  ['vscodevim.vim', ['vscodevim.vim'], true],
  ['VSCodeVim.vim', ['vscodevim.Vim'], true],
  ['vscodevim.vim', ['vscodevim'], true],
  ['vscodevim.vim', ['*'], true],
  ['vscodevim.vim', ['vim', 'vscodevim.other', 'vscode'], false],
  ['vscodevim.vim', [], false],
])('%s under %j: %s', (id, allowed, answer) => {
  expect(isAllowedExtension(id, allowed)).toBe(answer);
});
