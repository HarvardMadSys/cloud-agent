// How the tests of a server's page open it, move between its tabs and choose what is in its menu.

import { fireEvent, render, screen, within } from '@testing-library/react';
import { beforeAll, vi } from 'vitest';

import type { ServerTab } from '../../serverName';
import { DeferredValueTabs } from './DeferredValueTabs';
import ServerPage from './ServerPage';

// Settings and Lease are there as soon as they are opened.
beforeAll(() => DeferredValueTabs.load());

/** Opens the page of the server on the host `id`, or of the managed server with that id. */
export function openServer(id = 'runner-a', tab: ServerTab = 'overview') {
  const { rerender, unmount } = render(<ServerPage id={id} tab={tab} />);
  return {
    /** What following the tab's link does: the layout draws the page with another tab. */
    showTab: (next: ServerTab) => rerender(<ServerPage id={id} tab={next} />),
    leave: unmount,
  };
}

/** Waits until the server is on the page. `vi.waitFor` also works under fake timers. */
export async function serverShown(name = 'runner-a'): Promise<void> {
  await vi.waitFor(() => {
    if (!screen.queryByRole('heading', { level: 1, name })) throw new Error(`no page of ${name}`);
  });
}

/** Waits until the dialog has read the server again: its button does nothing before. */
export async function removalRead(): Promise<void> {
  await vi.waitFor(() => {
    const button = within(screen.getByRole('dialog')).getByRole('button', { name: /^Remove/ });
    if (button.getAttribute('aria-disabled') !== 'false') throw new Error('still reading');
  });
}

/** Chooses `item` in the server's menu, once the server is on the page. */
export async function chooseAction(item: string): Promise<void> {
  fireEvent.click(await vi.waitFor(() => screen.getByRole('button', { name: 'Server actions' })));
  fireEvent.click(screen.getByRole('menuitem', { name: item }));
  if (item === 'Remove server') await removalRead();
}
