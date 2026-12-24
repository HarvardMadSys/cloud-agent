// @vitest-environment jsdom
import { act, cleanup, render, renderHook, screen } from '@testing-library/react';
import '@testing-library/jest-dom/vitest';
import { StrictMode } from 'react';
import { afterEach, beforeAll, beforeEach, expect, it, vi } from 'vitest';

import { LocaleProvider, useLocale } from '@/components/providers/LocaleProvider';
import { LOCALE_STORAGE_KEY } from '@/lib/i18n/locales';
import { loadDictionary } from '@/lib/i18n/translate';
import { APIError, Refusal } from '@/lib/utils/errors';
import { deferred } from '@/test/deferred';

import { leaving, useAction } from './useAction';

beforeAll(async () => {
  await loadDictionary('zh-CN');
});
beforeEach(() => {
  vi.spyOn(console, 'error').mockImplementation(() => {});
});
afterEach(() => {
  // React says there when something is written that must not be.
  expect(console.error).not.toHaveBeenCalled();
  cleanup();
  localStorage.clear();
  vi.restoreAllMocks();
  vi.useRealTimers();
});

it('sends once for two presses in one tick, and again once the first has ended', async () => {
  const { result } = renderHook(() => useAction());
  const request = deferred();
  const send = vi.fn(() => request.promise);
  let presses!: Promise<boolean>[];
  act(() => {
    presses = [result.current.run(send), result.current.run(send)];
  });
  expect(send).toHaveBeenCalledOnce();
  expect(result.current.busy).toBe(true);

  await act(async () => request.resolve());
  expect(await Promise.all(presses)).toEqual([true, false]);
  expect(result.current.busy).toBe(false);

  await act(async () => void result.current.run(send));
  expect(send).toHaveBeenCalledTimes(2);
});

it('says why one failed, and takes it away as the next is sent', async () => {
  const { result } = renderHook(() => useAction());
  const refusal = new APIError('taken', 'That name is taken.', 409);
  let ended: boolean | undefined;
  await act(async () => {
    ended = await result.current.run(() => Promise.reject(refusal));
  });
  expect(ended).toBe(false);
  expect(result.current).toMatchObject({
    busy: false,
    error: 'That name is taken.',
    cause: refusal,
  });

  const next = deferred();
  act(() => void result.current.run(() => next.promise));
  expect(result.current).toMatchObject({ busy: true, error: null, cause: undefined });
  await act(async () => next.resolve());
  expect(result.current.error).toBeNull();
});

it('ends with an error where the action throws before it sends anything', async () => {
  const { result } = renderHook(() => useAction());
  await act(
    async () =>
      void (await result.current.run(() => {
        throw new Error('Enter a name.');
      })),
  );
  expect(result.current).toMatchObject({ busy: false, error: 'Enter a name.' });
});

it('shows a failure found elsewhere until it is cleared', () => {
  const { result } = renderHook(() => useAction());
  act(() => result.current.fail(new Refusal('account.passwordMismatch')));
  expect(result.current).toMatchObject({ busy: false, error: 'Passwords do not match.' });
  act(() => result.current.clear());
  expect(result.current).toMatchObject({ error: null, cause: undefined });
});

it('writes nothing once the screen has gone, though the action goes on', async () => {
  const describe = vi.fn(() => 'Refused.');
  let draws = 0;
  const { result, unmount } = renderHook(() => {
    draws += 1;
    return useAction(describe);
  });
  const [request, kept] = [deferred(), vi.fn()];
  let ended!: Promise<boolean>;
  act(() => {
    ended = result.current.run(() => request.promise.catch(kept).then(() => Promise.reject()));
  });
  const before = draws;
  unmount();
  await act(async () => request.reject(new Error('Too late')));
  expect(await ended).toBe(false);
  expect(kept).toHaveBeenCalledOnce();
  expect(draws).toBe(before);
  expect(describe).not.toHaveBeenCalled();
});

it('works under Strict Mode, which mounts it twice', async () => {
  const { result } = renderHook(() => useAction(), { wrapper: StrictMode });
  await act(async () => void result.current.run(() => Promise.reject(new Error('Refused.'))));
  expect(result.current).toMatchObject({ busy: false, error: 'Refused.' });
});

it('names the row that is busy, and words its error for it', async () => {
  const words = (cause: unknown, key: string | true) => `${key}: ${(cause as Error).message}`;
  const { result } = renderHook(() => useAction<string>(words));
  const request = deferred();
  const other = vi.fn(async () => {});
  act(() => {
    void result.current.run(() => request.promise, 'one');
    void result.current.run(other, 'two');
  });
  // One request at a time, whatever the row.
  expect(other).not.toHaveBeenCalled();
  expect(result.current.busy === 'one').toBe(true);
  expect(result.current.busy === 'two').toBe(false);

  await act(async () => request.reject(new Error('refused')));
  expect(result.current).toMatchObject({ busy: false, error: 'one: refused' });
});

it('keeps `run` and `clear` across renders', () => {
  const { result, rerender } = renderHook(() => useAction(() => 'Another function each time'));
  const { run, clear, fail } = result.current;
  rerender();
  expect(result.current).toMatchObject({ run, clear, fail });
});

it.each([
  ['Back returns to the page', () => window.dispatchEvent(new Event('pageshow'))],
  ['the browser has not left it after a while', () => vi.advanceTimersByTime(15_000)],
])('waits for the page to go, and is ready again once %s', async (_, end) => {
  vi.useFakeTimers();
  const { result } = renderHook(() => useAction());
  act(() => void result.current.run(leaving));
  await act(async () => vi.advanceTimersByTime(14_999));
  expect(result.current.busy).toBe(true);
  await act(async () => end());
  expect(result.current.busy).toBe(false);
});

it('says an error on screen again in a new language', async () => {
  localStorage.setItem(LOCALE_STORAGE_KEY, 'en');
  let action!: ReturnType<typeof useAction>;
  let setLocale!: ReturnType<typeof useLocale>['setLocale'];
  function Form() {
    ({ setLocale } = useLocale());
    action = useAction();
    return <p>{action.error}</p>;
  }
  render(
    <LocaleProvider>
      <Form />
    </LocaleProvider>,
  );
  const show = (cause: unknown) =>
    act(async () => void action.run(() => Promise.reject(cause as Error)));

  await show(new APIError('NETWORK_ERROR', 'Failed to fetch'));
  expect(screen.getByText('Network error. Please check your connection.')).toBeInTheDocument();
  await act(async () => setLocale('zh-CN'));
  expect(screen.getByText('网络错误，请检查网络连接。')).toBeInTheDocument();

  await show(new Refusal('account.passwordMismatch'));
  expect(screen.getByText('两次输入的密码不一致。')).toBeInTheDocument();
  await act(async () => setLocale('en'));
  expect(screen.getByText('Passwords do not match.')).toBeInTheDocument();
});
