// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';

import { act, cleanup, fireEvent, render, screen } from '@testing-library/react';
import { createRef, useState } from 'react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { Button } from './Button';
import { Tooltip, TOOLTIP_DELAY_MS } from './Tooltip';
import { press } from '@/test/heldRequest';

// jsdom has no focus heuristics, so each test says whether the browser would show the focus as
// visible.
let keyboard = false;
const matches = Element.prototype.matches;

beforeEach(() => {
  keyboard = false;
  vi.useFakeTimers();
  vi.spyOn(Element.prototype, 'matches').mockImplementation(function (
    this: Element,
    selector: string,
  ) {
    if (selector !== ':focus-visible') return matches.call(this, selector);
    return keyboard && document.activeElement === this;
  });
});

afterEach(() => {
  cleanup();
  vi.useRealTimers();
  vi.restoreAllMocks();
});

function IconButton({
  label,
  tip = label,
  onTouch,
}: {
  label: string;
  tip?: string;
  onTouch?: boolean;
}) {
  return (
    <Tooltip content={tip} onTouch={onTouch}>
      <button type="button" aria-label={label}>
        <svg aria-hidden="true" />
      </button>
    </Tooltip>
  );
}

function shownTooltip() {
  return screen.queryAllByRole('tooltip', { hidden: true }).find((tip) => !tip.hidden) ?? null;
}

function hover(element: Element, pointerType = 'mouse') {
  fireEvent.pointerEnter(element, { pointerType });
}

function wait(ms: number) {
  act(() => {
    vi.advanceTimersByTime(ms);
  });
}

describe('Tooltip', () => {
  it('shows after the pointer rests on the control for the delay, and hides when it leaves', () => {
    render(<IconButton label="View options" />);
    const button = screen.getByRole('button', { name: 'View options' });

    hover(button);
    wait(TOOLTIP_DELAY_MS - 1);
    expect(shownTooltip()).toBeNull();
    wait(1);
    expect(shownTooltip()).toHaveTextContent('View options');

    fireEvent.pointerLeave(button, { pointerType: 'mouse' });
    wait(200);
    expect(shownTooltip()).toBeNull();
  });

  it('never shows for a pointer that only passes over', () => {
    render(<IconButton label="View options" />);
    const button = screen.getByRole('button', { name: 'View options' });

    hover(button);
    wait(TOOLTIP_DELAY_MS / 2);
    fireEvent.pointerLeave(button, { pointerType: 'mouse' });
    wait(TOOLTIP_DELAY_MS * 2);
    expect(shownTooltip()).toBeNull();
  });

  it('stays while the pointer moves onto it', () => {
    render(<IconButton label="View options" />);
    const button = screen.getByRole('button', { name: 'View options' });
    hover(button);
    wait(TOOLTIP_DELAY_MS);
    const tip = shownTooltip()!;

    fireEvent.pointerLeave(button, { pointerType: 'mouse' });
    fireEvent.pointerEnter(tip, { pointerType: 'mouse' });
    wait(1000);
    expect(shownTooltip()).toBe(tip);

    fireEvent.pointerLeave(tip, { pointerType: 'mouse' });
    wait(200);
    expect(shownTooltip()).toBeNull();
  });

  it('shows the next one at once as the pointer moves along a row, and one at a time', () => {
    render(
      <>
        <IconButton label="Search tasks" />
        <IconButton label="View options" />
      </>,
    );
    const search = screen.getByRole('button', { name: 'Search tasks' });
    const view = screen.getByRole('button', { name: 'View options' });

    hover(search);
    wait(TOOLTIP_DELAY_MS);
    fireEvent.pointerLeave(search, { pointerType: 'mouse' });
    hover(view);
    expect(shownTooltip()).toHaveTextContent('View options');
    expect(
      screen.queryAllByRole('tooltip', { hidden: true }).filter((tip) => !tip.hidden),
    ).toHaveLength(1);
  });

  it('shows nothing for touch, nor for the focus a tap or click leaves', () => {
    render(<IconButton label="View options" />);
    const button = screen.getByRole('button', { name: 'View options' });

    hover(button, 'touch');
    wait(TOOLTIP_DELAY_MS * 2);
    expect(shownTooltip()).toBeNull();

    act(() => button.focus());
    wait(TOOLTIP_DELAY_MS * 2);
    expect(shownTooltip()).toBeNull();
  });

  it('opens on a touch press where asked, until the next press anywhere', () => {
    const tap = (element: Element) => {
      fireEvent.pointerDown(element, { pointerType: 'touch' });
      fireEvent.click(element);
    };
    const blocked = <IconButton label="Fork" tip="Wait for the run to finish." onTouch />;
    const { rerender } = render(blocked);
    const button = screen.getByRole('button', { name: 'Fork' });
    tap(button);
    expect(shownTooltip()).toHaveTextContent('Wait for the run to finish.');
    tap(document.body);
    expect(shownTooltip()).toBeNull();

    tap(button);
    rerender(<IconButton label="Fork" />);
    expect(shownTooltip()).toBeNull();
    rerender(blocked);

    // A mouse's press hides a tooltip here as anywhere.
    fireEvent.pointerDown(button, { pointerType: 'mouse' });
    fireEvent.click(button);
    expect(shownTooltip()).toBeNull();
  });

  it('hears a press on a `Button` that waits, which takes no `onClick` then', () => {
    const onClick = vi.fn();
    render(
      <Tooltip content="These files were not saved." onTouch>
        <Button held onClick={onClick}>
          Restore
        </Button>
      </Tooltip>,
    );
    const button = screen.getByRole('button', { name: 'Restore' });
    fireEvent.pointerDown(button, { pointerType: 'touch' });
    fireEvent.click(button);
    expect(shownTooltip()).toHaveTextContent('These files were not saved.');
    fireEvent.pointerDown(document.body, { pointerType: 'touch' });
    expect(shownTooltip()).toBeNull();

    // Enter: a click with no pointer before it takes away the tip that focus showed.
    keyboard = true;
    act(() => button.focus());
    expect(shownTooltip()).not.toBeNull();
    fireEvent.click(button);
    expect(shownTooltip()).toBeNull();
    expect(onClick).not.toHaveBeenCalled();
  });

  it('shows at once on keyboard focus and hides when focus leaves', () => {
    keyboard = true;
    render(<IconButton label="View options" />);
    const button = screen.getByRole('button', { name: 'View options' });

    act(() => button.focus());
    expect(shownTooltip()).toHaveTextContent('View options');

    hover(button);
    fireEvent.pointerLeave(button, { pointerType: 'mouse' });
    wait(200);
    expect(shownTooltip()).not.toBeNull();

    act(() => button.blur());
    expect(shownTooltip()).toBeNull();
  });

  it('hides on Escape and keeps the key from the page, focus staying put', () => {
    keyboard = true;
    // The task page stops the run on an Escape nobody claimed (escapeStopsRun.ts),
    // and closes its inspector on one in the capture phase.
    const stopRun = vi.fn((event: KeyboardEvent) => {
      if (!event.defaultPrevented) return 'stopped';
    });
    const closeInspector = vi.fn();
    render(<IconButton label="Open workspace" />);
    window.addEventListener('keydown', stopRun);
    window.addEventListener('keydown', closeInspector, true);
    try {
      const button = screen.getByRole('button', { name: 'Open workspace' });
      act(() => button.focus());
      expect(shownTooltip()).not.toBeNull();

      const event = fireEvent.keyDown(button, { key: 'Escape' });
      expect(event).toBe(false);
      expect(shownTooltip()).toBeNull();
      expect(button).toHaveFocus();
      expect(stopRun).not.toHaveBeenCalled();
      expect(closeInspector).not.toHaveBeenCalled();

      fireEvent.keyDown(button, { key: 'Escape' });
      expect(closeInspector).toHaveBeenCalledTimes(1);
      expect(stopRun).toHaveReturnedWith('stopped');
    } finally {
      window.removeEventListener('keydown', stopRun);
      window.removeEventListener('keydown', closeInspector, true);
    }
  });

  it('hides on Escape before a page listener added ahead of every tooltip', () => {
    keyboard = true;
    // The page's listener is on the window before any tooltip has mounted, as
    // when a page registers its handler first and a tooltip mounts later.
    const earlier = vi.fn();
    window.addEventListener('keydown', earlier, true);
    try {
      render(<IconButton label="Open workspace" />);
      const button = screen.getByRole('button', { name: 'Open workspace' });
      act(() => button.focus());
      expect(shownTooltip()).not.toBeNull();

      fireEvent.keyDown(button, { key: 'Escape' });
      expect(shownTooltip()).toBeNull();
      expect(earlier).not.toHaveBeenCalled();
    } finally {
      window.removeEventListener('keydown', earlier, true);
    }
  });

  it('leaves Escape alone while an IME composition ends', () => {
    keyboard = true;
    render(<IconButton label="Open workspace" />);
    const button = screen.getByRole('button', { name: 'Open workspace' });
    act(() => button.focus());

    expect(fireEvent.keyDown(button, { key: 'Escape', isComposing: true })).toBe(true);
    expect(shownTooltip()).not.toBeNull();
  });

  it('hides on a press or click until the pointer comes back', () => {
    render(<IconButton label="Prompt options" />);
    const button = screen.getByRole('button', { name: 'Prompt options' });
    hover(button);
    wait(TOOLTIP_DELAY_MS);

    fireEvent.pointerDown(button, { pointerType: 'mouse' });
    fireEvent.click(button);
    wait(TOOLTIP_DELAY_MS * 2);
    expect(shownTooltip()).toBeNull();
  });

  it('hides while the menu it opens is open, and keeps a side panel toggle’s', () => {
    function Triggers() {
      const [menu, setMenu] = useState(false);
      const [panel, setPanel] = useState(false);
      return (
        <>
          <Tooltip content="Task actions">
            <button
              type="button"
              aria-label="Task actions"
              aria-haspopup="menu"
              aria-expanded={menu}
              onKeyDown={(event) => event.key === 'ArrowDown' && setMenu(true)}
            />
          </Tooltip>
          <Tooltip content="Close workspace">
            <button
              type="button"
              aria-label="Close workspace"
              aria-expanded={panel}
              onKeyDown={(event) => event.key === 'ArrowDown' && setPanel(true)}
            />
          </Tooltip>
        </>
      );
    }
    keyboard = true;
    render(<Triggers />);
    const actions = screen.getByRole('button', { name: 'Task actions' });
    act(() => actions.focus());
    expect(shownTooltip()).toHaveTextContent('Task actions');
    fireEvent.keyDown(actions, { key: 'ArrowDown' });
    expect(shownTooltip()).toBeNull();
    expect(fireEvent.keyDown(actions, { key: 'Escape' })).toBe(true);

    const workspace = screen.getByRole('button', { name: 'Close workspace' });
    act(() => workspace.focus());
    fireEvent.keyDown(workspace, { key: 'ArrowDown' });
    expect(workspace).toHaveAttribute('aria-expanded', 'true');
    expect(shownTooltip()).toHaveTextContent('Close workspace');
  });

  it('leaves the name to the control and describes it only when it says more', () => {
    render(
      <>
        <IconButton label="Prompt options" />
        <IconButton label="Open workspace" tip="Open workspace (Ctrl + Shift + E)" />
      </>,
    );
    const options = screen.getByRole('button', { name: 'Prompt options' });
    expect(options).not.toHaveAttribute('aria-describedby');
    expect(options).not.toHaveAttribute('title');

    const workspace = screen.getByRole('button', { name: 'Open workspace' });
    expect(workspace).toHaveAccessibleDescription('Open workspace (Ctrl + Shift + E)');
    expect(shownTooltip()).toBeNull();

    hover(options);
    wait(TOOLTIP_DELAY_MS);
    expect(shownTooltip()).toHaveAttribute('aria-hidden', 'true');
    expect(screen.queryByRole('tooltip')).toBeNull();
    expect(options).toHaveAccessibleName('Prompt options');
  });

  it('draws a shortcut in a keycap after the name, and leaves the keys to aria-keyshortcuts', () => {
    render(
      <Tooltip content="Search tasks" shortcut="⌘K">
        <button type="button" aria-label="Search tasks" aria-keyshortcuts="Meta+K">
          <svg aria-hidden="true" />
        </button>
      </Tooltip>,
    );
    const button = screen.getByRole('button', { name: 'Search tasks' });
    expect(button).not.toHaveAttribute('aria-describedby');
    expect(button).toHaveAccessibleDescription('');
    expect(button).toHaveAttribute('aria-keyshortcuts', 'Meta+K');

    hover(button);
    wait(TOOLTIP_DELAY_MS);
    const tip = shownTooltip();
    expect(tip).toHaveAttribute('aria-hidden', 'true');
    expect(tip?.querySelector('kbd')?.textContent).toBe('⌘K');
    expect(tip?.textContent).toBe('Search tasks ⌘K');
  });

  it('keeps the control’s own ref and handlers', () => {
    const ref = createRef<HTMLButtonElement>();
    const onClick = vi.fn();
    const onClickCapture = vi.fn();
    const onFocus = vi.fn();
    const onPointerEnter = vi.fn();
    render(
      <Tooltip content="Send">
        <button
          ref={ref}
          type="button"
          aria-label="Send"
          aria-describedby="hint"
          onClick={onClick}
          onClickCapture={onClickCapture}
          onFocus={onFocus}
          onPointerEnter={onPointerEnter}
        />
      </Tooltip>,
    );
    const button = screen.getByRole('button', { name: 'Send' });
    expect(ref.current).toBe(button);
    expect(button).toHaveAttribute('aria-describedby', 'hint');

    hover(button);
    press(button);
    expect(onPointerEnter).toHaveBeenCalledTimes(1);
    expect(onFocus).toHaveBeenCalledTimes(1);
    expect(onClick).toHaveBeenCalledTimes(1);
    expect(onClickCapture).toHaveBeenCalledTimes(1);
  });
});
