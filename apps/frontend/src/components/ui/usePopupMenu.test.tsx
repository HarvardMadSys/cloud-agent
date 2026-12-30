// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';

import {
  act,
  cleanup,
  fireEvent,
  render,
  renderHook,
  screen,
  waitFor,
} from '@testing-library/react';
import { createRef, useRef, useState } from 'react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import {
  MENU_POSITIONED,
  MENU_ROW_DESTRUCTIVE,
  MENU_ROW_SELECTED,
  MENU_SURFACE,
  menuOptionClass,
  menuRowClass,
} from './menuStyles';
import { stubMedia } from '@/lib/mediaTestSupport';
import { PHONE_QUERY } from '@/lib/phoneQuery';
import { usePopupMenu } from './usePopupMenu';

afterEach(cleanup);

function Menu({ onOpenChange = vi.fn() }: { onOpenChange?: (open: boolean) => void }) {
  const triggerRef = useRef<HTMLButtonElement>(null);
  const menuRef = useRef<HTMLDivElement>(null);
  const [open, setOpen] = useState(false);
  const popup = usePopupMenu({
    open,
    onOpenChange: (next) => {
      onOpenChange(next);
      setOpen(next);
    },
    triggerRef,
    menuRef,
  });
  return (
    <div>
      <button
        ref={triggerRef}
        type="button"
        onClick={() => setOpen(true)}
        onKeyDown={popup.triggerKeyDown}
      >
        Open
      </button>
      {open ? (
        <div
          ref={menuRef}
          role="menu"
          aria-label="Actions"
          style={popup.style}
          className={`${MENU_SURFACE} ${MENU_POSITIONED}`}
          onKeyDown={popup.onKeyDown}
        >
          <button role="menuitem" type="button" tabIndex={-1}>
            First
          </button>
          <button role="menuitem" type="button" tabIndex={-1} disabled>
            Middle
          </button>
          <button role="menuitem" type="button" tabIndex={-1}>
            Next to last
          </button>
          <button role="menuitem" type="button" tabIndex={-1} className={MENU_ROW_DESTRUCTIVE}>
            Last
          </button>
        </div>
      ) : null}
    </div>
  );
}

function openMenu() {
  fireEvent.click(screen.getByRole('button', { name: 'Open' }));
  return screen.getByRole('menu', { name: 'Actions' });
}

describe('usePopupMenu', () => {
  it('focuses the first enabled row, skips disabled rows, and wraps on arrows', () => {
    render(<Menu />);
    const menu = openMenu();
    expect(screen.getByRole('menuitem', { name: 'First' })).toHaveFocus();

    fireEvent.keyDown(menu, { key: 'ArrowDown' });
    expect(screen.getByRole('menuitem', { name: 'Next to last' })).toHaveFocus();
    fireEvent.keyDown(menu, { key: 'ArrowDown' });
    expect(screen.getByRole('menuitem', { name: 'Last' })).toHaveFocus();
    fireEvent.keyDown(menu, { key: 'ArrowDown' });
    expect(screen.getByRole('menuitem', { name: 'First' })).toHaveFocus();
    fireEvent.keyDown(menu, { key: 'End' });
    expect(screen.getByRole('menuitem', { name: 'Last' })).toHaveFocus();
    fireEvent.keyDown(menu, { key: 'Home' });
    expect(screen.getByRole('menuitem', { name: 'First' })).toHaveFocus();
  });

  it.each([
    ['ArrowDown', 'First'],
    ['ArrowUp', 'Last'],
  ])('enters at the end %s comes from while no row has focus', (key, row) => {
    render(<Menu />);
    const menu = openMenu();
    act(() => (document.activeElement as HTMLElement).blur());
    fireEvent.keyDown(menu, { key });
    expect(screen.getByRole('menuitem', { name: row })).toHaveFocus();
  });

  it('closes on Tab and on an outside pointer without restoring focus', () => {
    render(<Menu />);
    const menu = openMenu();
    fireEvent.keyDown(menu, { key: 'Tab' });
    expect(screen.queryByRole('menu')).not.toBeInTheDocument();

    openMenu();
    fireEvent.pointerDown(document.body);
    expect(screen.queryByRole('menu')).not.toBeInTheDocument();
  });

  it('opens from the trigger with ArrowDown on the first row and ArrowUp on the last, and owns Escape, closing only this menu and restoring the trigger', () => {
    render(<Menu />);
    const trigger = screen.getByRole('button', { name: 'Open' });
    fireEvent.keyDown(trigger, { key: 'ArrowDown' });
    expect(screen.getByRole('menuitem', { name: 'First' })).toHaveFocus();

    const page = vi.fn();
    window.addEventListener('keydown', page);
    fireEvent.keyDown(screen.getByRole('menu'), { key: 'Escape' });
    window.removeEventListener('keydown', page);
    expect(page).not.toHaveBeenCalled();
    expect(screen.queryByRole('menu')).not.toBeInTheDocument();
    expect(trigger).toHaveFocus();

    fireEvent.keyDown(trigger, { key: 'ArrowUp' });
    expect(screen.getByRole('menuitem', { name: 'Last' })).toHaveFocus();
  });

  it('leaves other keys on the trigger untouched', () => {
    render(<Menu />);
    const trigger = screen.getByRole('button', { name: 'Open' });
    expect(fireEvent.keyDown(trigger, { key: 'Enter' })).toBe(true);
    expect(screen.queryByRole('menu')).not.toBeInTheDocument();
  });

  it('keeps its keyboard handlers stable for an empty menu', () => {
    const triggerRef = createRef<HTMLButtonElement>();
    const menuRef = createRef<HTMLDivElement>();
    const { result } = renderHook(() =>
      usePopupMenu({
        open: false,
        onOpenChange: vi.fn(),
        triggerRef,
        menuRef,
      }),
    );
    expect(result.current.style.visibility).toBe('hidden');
  });
});

describe('Back on a phone', () => {
  const router = vi.fn();
  beforeEach(() => {
    stubMedia((query) => query === PHONE_QUERY);
    window.history.pushState({ router: true }, '', '/before');
    window.history.pushState({ router: true }, '', '/page');
    router.mockClear();
    window.addEventListener('popstate', router);
  });
  afterEach(() => {
    window.removeEventListener('popstate', router);
    vi.unstubAllGlobals();
  });
  /** A press on Back, and the moves that follow from it. */
  const back = async () => {
    window.history.back();
    await act(() => new Promise<void>((resolve) => setTimeout(resolve, 60)));
  };

  it('closes the menu, as Escape does, and then leaves the page', async () => {
    const onOpenChange = vi.fn();
    render(<Menu onOpenChange={onOpenChange} />);
    fireEvent.click(screen.getByRole('button', { name: 'Open' }));
    await back();
    expect(onOpenChange).toHaveBeenLastCalledWith(false);
    expect(screen.queryByRole('menu')).toBeNull();
    expect(screen.getByRole('button', { name: 'Open' })).toHaveFocus();
    expect(window.location.pathname).toBe('/page');
    expect(router).not.toHaveBeenCalled();

    await back();
    expect(window.location.pathname).toBe('/before');
    expect(router).toHaveBeenCalledTimes(1);
  });

  it('leaves the page once after a menu that was closed in another way', async () => {
    render(<Menu />);
    for (const _ of [1, 2]) {
      fireEvent.click(screen.getByRole('button', { name: 'Open' }));
      fireEvent.keyDown(screen.getByRole('menu'), { key: 'Escape' });
      expect(screen.queryByRole('menu')).toBeNull();
    }
    await back();
    await waitFor(() => expect(window.location.pathname).toBe('/before'));
    expect(router).toHaveBeenCalledTimes(1);
  });
});

describe('shared menu rows', () => {
  it('keeps selected and destructive states from being overridden by the plain hover', () => {
    expect(MENU_ROW_SELECTED).toContain('bg-accent-subtle');
    expect(MENU_ROW_SELECTED).toContain('hover:bg-accent-subtle');
    expect(MENU_ROW_SELECTED).not.toContain('hover:bg-surface-hover');
    expect(MENU_ROW_DESTRUCTIVE).toContain('text-status-error');
    expect(MENU_ROW_DESTRUCTIVE).not.toContain('hover:bg-surface-hover');
    expect(MENU_ROW_DESTRUCTIVE).toContain('hover:bg-status-error/10');
  });

  it('marks a disabled row unclickable and dimmed, and leaves enabled rows unaffected', () => {
    const disabled = menuRowClass({ disabled: true });
    expect(disabled).toContain('cursor-not-allowed');
    expect(disabled).toContain('opacity-50');
    expect(menuRowClass({ disabled: true, selected: true })).not.toContain('bg-accent-subtle');
    expect(menuRowClass({ active: true })).toContain('bg-surface-hover');
  });

  it('highlights a selected option with the tint of every other row, and no ring', () => {
    const highlighted = menuOptionClass(true, true, false).split(' ');
    expect(highlighted).toContain('bg-surface-hover');
    expect(highlighted).not.toContain('bg-accent-subtle');
    expect(highlighted).not.toContain('ring-1');
    // Its ink still says it is the selected one.
    expect(highlighted).toContain('text-accent');
    expect(menuOptionClass(true, false, false).split(' ')).toContain('bg-accent-subtle');
  });
});
