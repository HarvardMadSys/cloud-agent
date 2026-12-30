// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';
import { act, cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { useState } from 'react';
import { afterEach, describe, expect, it, vi } from 'vitest';

import { stubMedia } from '@/lib/mediaTestSupport';
import { pressOutsideDialog } from '@/test/dialogs';

import { Drawer } from './Drawer';

afterEach(cleanup);

function OpenRow({ onClose = () => undefined }: { onClose?: () => void }) {
  const [open, setOpen] = useState(false);
  return (
    <>
      <button onClick={() => setOpen(true)}>Paused hazel</button>
      {open ? (
        <Drawer
          title="Paused hazel"
          description="Yesterday, 08:47"
          footer={<button>Undo</button>}
          onClose={() => {
            onClose();
            setOpen(false);
          }}
        >
          <p>Kernel update</p>
        </Drawer>
      ) : null}
    </>
  );
}

function openRow(onClose?: () => void) {
  render(<OpenRow onClose={onClose} />);
  const opener = screen.getByRole('button', { name: 'Paused hazel' });
  opener.focus();
  fireEvent.click(opener);
  return { opener, drawer: screen.getByRole('dialog', { name: 'Paused hazel' }) };
}

describe('the drawer', () => {
  it('is a modal dialog, named by its title and described by what is under it', () => {
    const { drawer } = openRow();
    expect(drawer).toHaveAttribute('aria-modal', 'true');
    expect(drawer).toHaveAccessibleDescription('Yesterday, 08:47');
    expect(within(drawer).getByText('Kernel update')).toBeVisible();
    expect(within(drawer).getByRole('button', { name: 'Undo' })).toBeVisible();
    expect(within(drawer).getByRole('button', { name: 'Close' })).toHaveFocus();
  });

  it.each([
    ['Escape', () => fireEvent.keyDown(document.activeElement!, { key: 'Escape' })],
    ['a press beside it', pressOutsideDialog],
    ['its button', () => fireEvent.click(screen.getByRole('button', { name: 'Close' }))],
  ])('closes with %s, and gives the focus back to the row', (_, close) => {
    const onClose = vi.fn();
    const { opener } = openRow(onClose);
    close();
    expect(onClose).toHaveBeenCalledOnce();
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
    expect(opener).toHaveFocus();
  });

  it('closes with Back on a wide screen only where it asks for that', async () => {
    stubMedia(() => false);
    window.history.pushState(null, '', '/before');
    window.history.pushState(null, '', '/page');
    const onClose = vi.fn();
    const drawer = (backCloses?: boolean) => (
      <Drawer title="Paused hazel" onClose={onClose} backCloses={backCloses}>
        <p>Kernel update</p>
      </Drawer>
    );
    render(drawer(true));
    act(() => window.history.back());
    await waitFor(() => expect(onClose).toHaveBeenCalledTimes(1));
    expect(window.location.pathname).toBe('/page');
    cleanup();

    render(drawer());
    act(() => window.history.back());
    await waitFor(() => expect(window.location.pathname).toBe('/before'));
    expect(onClose).toHaveBeenCalledTimes(1);
    vi.unstubAllGlobals();
  });
});
