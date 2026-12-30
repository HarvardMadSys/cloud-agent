// @vitest-environment jsdom
import { act, cleanup, renderHook, waitFor } from '@testing-library/react';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import { useBackCloses } from './backCloses';
import { stubMedia } from './mediaTestSupport';
import { PHONE_QUERY } from './phoneQuery';

/** What the router hears of a move. */
const router = vi.fn();

beforeEach(() => {
  stubMedia((query) => query === PHONE_QUERY);
  window.history.pushState({ router: true }, '', `/before-${Math.random()}`);
  window.history.pushState({ router: true }, '', '/task');
  router.mockClear();
  window.addEventListener('popstate', router);
});
afterEach(() => {
  cleanup();
  window.removeEventListener('popstate', router);
  vi.unstubAllGlobals();
});

/** Something over the page, closed by Back as the app would close it. */
function show(onAnyScreen = false) {
  const close = vi.fn();
  const view = renderHook(({ open }) => useBackCloses(open, close, onAnyScreen), {
    initialProps: { open: true },
  });
  const shut = () => view.rerender({ open: false });
  close.mockImplementation(shut);
  return { close, shut };
}

/** A press on Back, and the moves that follow from it. */
const back = async () => {
  window.history.back();
  await act(() => new Promise<void>((resolve) => setTimeout(resolve, 60)));
};

it('closes what is open, the last opened first, and then leaves the page', async () => {
  const pane = show();
  const dialog = show();
  await back();
  expect(dialog.close).toHaveBeenCalledTimes(1);
  expect(pane.close).not.toHaveBeenCalled();
  await back();
  expect(pane.close).toHaveBeenCalledTimes(1);
  expect(router).not.toHaveBeenCalled();
  expect(window.location.pathname).toBe('/task');

  await back();
  expect(router).toHaveBeenCalledTimes(1);
  expect(window.location.pathname).toMatch(/^\/before/);
});

it('leaves the page at once when all that was open has been closed in another way', async () => {
  const pane = show();
  const dialog = show();
  dialog.shut();
  pane.shut();
  await back();
  await waitFor(() => expect(window.location.pathname).toMatch(/^\/before/));
  expect(router).toHaveBeenCalledTimes(1);
});

it('closes what is left open under something closed in another way', async () => {
  const pane = show();
  show().shut();
  await back();
  await waitFor(() => expect(pane.close).toHaveBeenCalledTimes(1));
  expect(window.location.pathname).toBe('/task');
});

it('makes one entry for things that open one after the other', () => {
  const entries = window.history.length;
  show().shut();
  show().shut();
  show();
  expect(window.history.length).toBe(entries + 1);
});

it('keeps the entry of a dialog that does not close while it saves', async () => {
  const dialog = show();
  dialog.close.mockImplementation(() => undefined);
  await back();
  expect(dialog.close).toHaveBeenCalledTimes(1);
  await waitFor(() => expect(window.history.state.openOver.depth).toBe(1));
  await back();
  expect(dialog.close).toHaveBeenCalledTimes(2);
  expect(window.location.pathname).toBe('/task');
});

it('keeps the address the page moved on to while something was open', async () => {
  const pane = show();
  window.history.replaceState({ router: 'next' }, '', '/next-turn');
  await back();
  expect(pane.close).toHaveBeenCalledTimes(1);
  expect(window.location.pathname).toBe('/next-turn');
  expect(window.history.state.router).toBe('next');
});

it.each([
  ['a part of the address, as a closed drawer does', '/task?entry=5', '/task'],
  ['the whole address, as an archived task does', '/task', '/'],
])('leaves with one press after the page replaced %s', async (_what, first, then) => {
  window.history.replaceState(null, '', first);
  show().shut();
  window.history.replaceState(null, '', then);
  await back();
  await waitFor(() => expect(window.location.pathname).toMatch(/^\/before/));
  expect(router).toHaveBeenCalledTimes(1);
  // The page's first entry has its last address too.
  window.history.forward();
  await waitFor(() => expect(window.location.pathname + window.location.search).toBe(then));
});

it('keeps the step that the address names now, and says nothing of a change to it', async () => {
  const named = vi.fn();
  window.addEventListener('hashchange', named);
  window.history.replaceState(null, '', '/task#run-1/step-3');
  show().shut();
  window.history.replaceState(null, '', '/task#run-1/step-2');
  const note = show();
  await back();
  expect(note.close).toHaveBeenCalledTimes(1);
  expect(window.location.hash).toBe('#run-1/step-2');
  expect(named).not.toHaveBeenCalled();

  // An address that the reader edits is still heard of.
  window.location.hash = '#run-1/step-3';
  await waitFor(() => expect(named).toHaveBeenCalledTimes(1));
  window.removeEventListener('hashchange', named);
});

it('takes over an entry that the page wrote its address in', async () => {
  show().shut();
  window.history.replaceState(null, '', '/task');
  const entries = window.history.length;
  const pane = show();
  expect(window.history.length).toBe(entries);
  await back();
  expect(pane.close).toHaveBeenCalledTimes(1);
  await back();
  await waitFor(() => expect(window.location.pathname).toMatch(/^\/before/));
});

it('keeps the address of a page opened by a link', async () => {
  window.history.pushState({ router: true }, '', '/linked');
  const dialog = show();
  await back();
  expect(dialog.close).toHaveBeenCalledTimes(1);
  expect(window.location.pathname).toBe('/linked');
});

it('leaves a return from another page to the router, also to a page with an entry left', async () => {
  show().shut();
  window.history.pushState({ router: true }, '', '/other');
  await back();
  expect(router).toHaveBeenCalledTimes(1);
  expect(window.location.pathname).toBe('/task');
  await back();
  await waitFor(() => expect(window.location.pathname).toMatch(/^\/before/));
});

it('leaves a wider screen’s history alone, except for what asks to be closed there too', async () => {
  stubMedia(() => false);
  const entries = window.history.length;
  const dialog = show();
  expect(window.history.length).toBe(entries);
  const drawer = show(true);
  await back();
  expect(drawer.close).toHaveBeenCalledTimes(1);
  expect(dialog.close).not.toHaveBeenCalled();
  expect(window.location.pathname).toBe('/task');
});
