// How the tests of a server's page open it, move between its tabs and choose what is in its menu.

import { fireEvent, render, screen } from '@testing-library/react';
import { vi } from 'vitest';

import type { ServerTab } from '../../serverName';
import ServerPage from './ServerPage';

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

/** Chooses `item` in the server's menu, once the server is on the page. */
export async function chooseAction(item: string): Promise<void> {
  fireEvent.click(await vi.waitFor(() => screen.getByRole('button', { name: 'Server actions' })));
  fireEvent.click(screen.getByRole('menuitem', { name: item }));
}
