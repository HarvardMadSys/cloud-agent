// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';
import { render } from '@testing-library/react';
import { expect, it } from 'vitest';

import { LocaleProvider } from '@/components/providers/LocaleProvider';
import type { CompositionEntryApi } from '@/lib/api/agents';
import { ItemsStrip } from './ItemsStrip';

const entry = (label: string, turnNo: number, eventId: number | null, tokens: number) =>
  ({
    category: 'tool_results',
    label,
    turn_no: turnNo,
    event_id: eventId,
    job_id: `turn-${turnNo}`,
    tokens,
    preview: '',
  }) as CompositionEntryApi;

it('draws the items in the order the request carried them, whatever order they are listed in', () => {
  // By size, as the server lists them. A turn's prompt has no event of its own.
  const listed = [
    entry('third', 2, 9, 60),
    entry('second', 1, 4, 30),
    entry('prompt', 1, null, 10),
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
