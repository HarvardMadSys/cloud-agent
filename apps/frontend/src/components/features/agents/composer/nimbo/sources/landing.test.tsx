// @vitest-environment jsdom
import { cleanup, renderHook } from '@testing-library/react';
import { afterEach, expect, it } from 'vitest';
import { useLanding } from './landing';

afterEach(cleanup);

it('is glad as it lands, without a word, and only then', () => {
  expect(renderHook(() => useLanding(false)).result.current).toBeNull();
  const { result } = renderHook(() => useLanding(true));
  expect(result.current).toMatchObject({ id: 'setup.landed', mood: 'happy' });
  expect(result.current?.says).toBeUndefined();
});
