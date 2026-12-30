// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';
import { render } from '@testing-library/react';
import { expect, it } from 'vitest';

import { LocaleProvider } from '@/components/providers/LocaleProvider';
import { compositionEntry, promptEntry } from '@/test/threadContext';
import { ItemsStrip } from './ItemsStrip';

it('draws the items in the order the request carried them, whatever order they are listed in', () => {
  // By size, as the server lists them.
  const listed = [
    compositionEntry({ name: 'third', turn_no: 2, span_id: '2:9', position: 2, tokens: 60 }),
    compositionEntry({ name: 'second', span_id: '1:4', position: 1, tokens: 30 }),
    promptEntry({ position: 0, tokens: 10 }),
  ];
  const { container } = render(
    <LocaleProvider>
      <ItemsStrip entries={listed} />
    </LocaleProvider>,
  );
  const marks = [...container.querySelectorAll('rect')];
  expect(marks.map((mark) => mark.textContent!.split(' · ')[0])).toEqual([
    'Run 1 prompt',
    'second',
    'third',
  ]);
  expect(marks.map((mark) => Number(mark.getAttribute('x')))).toEqual([0, 10, 40]);
});
