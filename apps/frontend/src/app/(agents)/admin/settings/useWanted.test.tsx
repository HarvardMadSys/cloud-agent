// @vitest-environment jsdom
import { act, fireEvent, renderHook } from '@testing-library/react';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';

import { useWanted } from './useWanted';

const LEASE = { document: 'compute', key: 'cloudlab.duration' } as const;
const scrollIntoView = vi.fn();
const byId = (id: string) => document.getElementById(id)!;

beforeEach(() => {
  scrollIntoView.mockClear();
  document.body.innerHTML = `<input id="find"><a id="link" href="#lease">Lease length</a>
    <main id="agents-workspace"><h2 id="heading" tabindex="-1"></h2><input id="lease"></main>`;
  byId('lease').scrollIntoView = scrollIntoView;
});
afterEach(() => {
  document.body.innerHTML = '';
});

/** Comes to the page with a link to the setting, whose row is drawn after `meanwhile`. */
async function landAfter(meanwhile: () => void) {
  const { result } = renderHook(() => useWanted());
  await act(() => new Promise((resolve) => setTimeout(resolve)));
  act(() => result.current.want(LEASE));
  act(meanwhile);
  act(() => result.current.land(byId('lease')));
  expect(result.current.wanted).toBeNull();
  return result;
}

it.each<[string, () => void, { focus: boolean; scroll: boolean }]>([
  ['nothing was done', () => {}, { focus: true, scroll: true }],
  [
    'something that takes no focus was clicked',
    () => fireEvent.pointerDown(byId('heading')),
    { focus: false, scroll: true },
  ],
  [
    'something was typed',
    () => fireEvent.keyDown(document.body, { key: 'a' }),
    { focus: false, scroll: true },
  ],
  ['another control has the focus', () => byId('find').focus(), { focus: false, scroll: false }],
  [
    'only the heading of the page has it',
    () => byId('heading').focus(),
    { focus: true, scroll: true },
  ],
  [
    'the window was left with the keyboard',
    () => fireEvent.keyDown(document.body, { key: 'Alt', altKey: true }),
    { focus: true, scroll: true },
  ],
  [
    'the page was scrolled with the wheel',
    () => {
      fireEvent.wheel(byId('agents-workspace'));
      fireEvent.scroll(byId('agents-workspace'));
    },
    { focus: false, scroll: false },
  ],
  [
    'the page has become shorter by itself',
    () => fireEvent.scroll(byId('agents-workspace')),
    { focus: true, scroll: true },
  ],
])('leads to a setting when %s', async (_, meanwhile, { focus, scroll }) => {
  await landAfter(meanwhile);
  expect(document.activeElement === byId('lease')).toBe(focus);
  expect(scrollIntoView).toHaveBeenCalledTimes(scroll ? 1 : 0);
});

it('counts only what was done since the last link', async () => {
  const result = await landAfter(() => fireEvent.pointerDown(byId('find')));
  fireEvent.pointerDown(byId('link'));
  byId('link').focus();
  act(() => {
    result.current.arrived();
    result.current.want(LEASE);
  });
  act(() => result.current.land(byId('lease')));
  expect(byId('lease')).toBe(document.activeElement);
});

it('forgets what was wanted once the address is another one', async () => {
  const { result } = renderHook(() => useWanted());
  const want = () => act(() => result.current.want(LEASE));
  want();
  expect(result.current.wanted).toEqual(LEASE);
  act(() => result.current.arrived());
  expect(result.current.wanted).toBeNull();
  want();
  act(() => void window.dispatchEvent(new PopStateEvent('popstate')));
  expect(result.current.wanted).toBeNull();
});
