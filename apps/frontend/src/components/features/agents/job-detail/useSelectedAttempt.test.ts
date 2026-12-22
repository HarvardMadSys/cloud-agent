// @vitest-environment jsdom
import { act, renderHook } from '@testing-library/react';
import { expect, it } from 'vitest';

import { useSelectedAttempt } from './useSelectedAttempt';

it('follows the newest attempt in every render, and forgets a choice when it changes', () => {
  const drawn: number[] = [];
  const { result, rerender } = renderHook(
    ({ jobId, live }) => {
      const selection = useSelectedAttempt(jobId, live);
      drawn.push(selection[0]);
      return selection;
    },
    { initialProps: { jobId: 'a', live: 0 } },
  );
  // The turn's events arrive: no render keeps the number it had before them.
  rerender({ jobId: 'a', live: 2 });
  expect(drawn).toEqual([0, 2]);

  act(() => result.current[1](1));
  expect(result.current[0]).toBe(1);
  rerender({ jobId: 'a', live: 2 });
  expect(result.current[0]).toBe(1);
  rerender({ jobId: 'a', live: 3 });
  expect(result.current[0]).toBe(3);

  act(() => result.current[1](1));
  rerender({ jobId: 'b', live: 3 });
  expect(result.current[0]).toBe(3);
});
