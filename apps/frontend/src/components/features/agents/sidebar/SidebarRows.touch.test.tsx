// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';
import { act, cleanup, fireEvent, render, screen, within } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { TaskRow, type RowActions } from './SidebarRows';
import { LONG_PRESS_MS } from './useRowLongPress';
import type { AgentJob } from '../types';

vi.mock('./useSessionReview', () => ({ useSessionReview: () => null }));
vi.mock('next/link', () => ({
  default: ({
    href,
    prefetch: _prefetch,
    children,
    ...props
  }: React.ComponentProps<'a'> & { prefetch?: boolean | null }) => (
    <a href={typeof href === 'string' ? href : ''} {...props}>
      {children}
    </a>
  ),
}));

const JOB: AgentJob = {
  id: 'job-1',
  threadId: 'job-1',
  turnNo: 1,
  title: 'Initial request',
  state: 'done',
  conversationState: 'idle',
  repo: 'owner/repo',
  baseSha: 'abcdef1',
  branch: 'agent/job-1',
  runtime: 'claude-code',
  model: 'model',
  sandbox: '',
  attempts: [],
  events: [],
  diffFiles: [],
  gates: [],
};
const ROW = {
  key: 'conversation-1',
  job: JOB,
  jobIds: [JOB.id, 'job-0'],
  archived: false,
  lastActivityAt: null,
};
function actions(): RowActions {
  return {
    activeKey: null,
    isUnread: () => false,
    onRead: vi.fn(),
    archiving: null,
    pinning: null,
    deleting: null,
    onArchive: vi.fn(),
    onSetPinned: vi.fn(),
    onDelete: vi.fn(),
  };
}

/** The browser's answer for the drawer and touch screens, which jsdom has none of. */
function compactScreen(matches: boolean) {
  vi.stubGlobal(
    'matchMedia',
    vi.fn((query: string) => ({
      matches,
      media: query,
      addEventListener: vi.fn(),
      removeEventListener: vi.fn(),
    })),
  );
}

const link = () => screen.getByRole('link', { name: JOB.title });
const more = () => screen.getByRole('button', { name: `More actions for ${JOB.title}` });
const items = () =>
  within(screen.getByRole('menu'))
    .getAllByRole('menuitem')
    .map((item) => item.textContent);

afterEach(() => {
  cleanup();
  vi.useRealTimers();
  vi.unstubAllGlobals();
});

describe('row actions on a touch screen and in the narrow drawer', () => {
  beforeEach(() => compactScreen(true));

  it('show More alone on the row, always and touch-sized, with the title clear of it', () => {
    render(<TaskRow row={ROW} {...actions()} />);
    // jsdom applies no media query, so the row's Pin and Archive are still in
    // the tree: their classes take them out of the drawer and off a touch screen.
    const buttons = screen.getAllByRole('button');
    expect(buttons.map((button) => button.getAttribute('aria-label'))).toEqual([
      'Pin task',
      'Archive task',
      `More actions for ${JOB.title}`,
    ]);
    for (const button of buttons.slice(0, 2))
      expect(button).toHaveClass('max-md:hidden', '[@media(pointer:coarse)]:hidden');
    expect(more().className).not.toMatch(/hidden/);
    expect(more()).toHaveClass('max-md:opacity-100', '[@media(pointer:coarse)]:opacity-100');
    expect(more()).toHaveClass('max-md:h-11', '[@media(pointer:coarse)]:h-11');
    // The title runs up to More's 44 px target.
    expect(link()).toHaveClass('max-md:pr-12', '[@media(pointer:coarse)]:pr-12');
  });

  it('put Pin and Archive in More’s menu, before permanent deletion', () => {
    const props = actions();
    render(<TaskRow row={ROW} {...props} />);
    fireEvent.click(more());
    expect(items()).toEqual(['Pin task', 'Archive task', 'Permanently delete…']);
    expect(screen.getByRole('menuitem', { name: 'Pin task' })).toHaveFocus();

    fireEvent.click(screen.getByRole('menuitem', { name: 'Pin task' }));
    expect(props.onSetPinned).toHaveBeenCalledWith(ROW.key, JOB.id, JOB.repo, true);
    expect(screen.queryByRole('menu')).not.toBeInTheDocument();
    expect(more()).toHaveFocus();

    fireEvent.click(more());
    fireEvent.click(screen.getByRole('menuitem', { name: 'Archive task' }));
    expect(props.onArchive).toHaveBeenCalledWith(ROW.key, JOB.id, ROW.jobIds);
    expect(props.onDelete).not.toHaveBeenCalled();
  });

  it('offer Unpin for a pinned row, and skip an archived row’s Archive', () => {
    const props = actions();
    const pinned = { ...ROW, archived: true, job: { ...JOB, pinnedAt: '2026-12-01T00:00:00Z' } };
    render(<TaskRow row={pinned} {...props} />);
    more().focus();
    fireEvent.keyDown(more(), { key: 'ArrowDown' });
    const unpin = screen.getByRole('menuitem', { name: 'Unpin task' });
    expect(unpin).toHaveFocus();
    expect(screen.getByRole('menuitem', { name: 'Archive task' })).toBeDisabled();
    // The keyboard passes over the disabled Archive.
    fireEvent.keyDown(unpin, { key: 'ArrowDown' });
    expect(screen.getByRole('menuitem', { name: 'Permanently delete…' })).toHaveFocus();

    fireEvent.click(unpin);
    expect(props.onSetPinned).toHaveBeenCalledWith(ROW.key, JOB.id, JOB.repo, false);
  });

  it('open the menu on a long press, without opening the conversation', () => {
    vi.useFakeTimers();
    const props = actions();
    // The phone's drawer closes on any click on a link inside it.
    const drawer = vi.fn();
    render(
      <div onClick={drawer}>
        <TaskRow row={ROW} {...props} />
      </div>,
    );
    fireEvent.pointerDown(link(), { pointerType: 'touch', isPrimary: true, clientX: 40 });
    act(() => vi.advanceTimersByTime(LONG_PRESS_MS - 1));
    expect(screen.queryByRole('menu')).not.toBeInTheDocument();
    act(() => vi.advanceTimersByTime(1));
    expect(items()).toEqual(['Pin task', 'Archive task', 'Permanently delete…']);
    expect(more()).toHaveAttribute('aria-expanded', 'true');

    fireEvent.pointerUp(link(), { pointerType: 'touch', isPrimary: true });
    // Lifting the finger makes no mouse events, which would focus the link and
    // so close the menu. A browser that still sends the click has it ignored.
    expect(fireEvent.touchEnd(link())).toBe(false);
    expect(fireEvent.click(link(), { detail: 1 })).toBe(false);
    expect(props.onRead).not.toHaveBeenCalled();
    expect(drawer).not.toHaveBeenCalled();
    // The browser's own long-press menu for the link does not open as well.
    expect(fireEvent.contextMenu(link())).toBe(false);

    // The next tap opens the conversation.
    fireEvent.keyDown(screen.getByRole('menu'), { key: 'Escape' });
    fireEvent.pointerDown(link(), { pointerType: 'touch', isPrimary: true, clientX: 40 });
    fireEvent.pointerUp(link(), { pointerType: 'touch', isPrimary: true });
    expect(fireEvent.touchEnd(link())).toBe(true);
    expect(fireEvent.click(link(), { detail: 1 })).toBe(true);
    expect(props.onRead).toHaveBeenCalledTimes(1);
    expect(drawer).toHaveBeenCalledTimes(1);
  });

  it('take Android’s long-press contextmenu as the press', () => {
    render(<TaskRow row={ROW} {...actions()} />);
    fireEvent.pointerDown(link(), { pointerType: 'touch', isPrimary: true });
    expect(fireEvent.contextMenu(link())).toBe(false);
    expect(screen.getByRole('menu')).toBeInTheDocument();
  });

  it('leave a press that moves, or ends early, to scrolling and tapping', () => {
    vi.useFakeTimers();
    const props = actions();
    render(<TaskRow row={ROW} {...props} />);
    fireEvent.pointerDown(link(), { pointerType: 'touch', isPrimary: true, clientY: 100 });
    fireEvent.pointerMove(link(), { pointerType: 'touch', isPrimary: true, clientY: 130 });
    act(() => vi.advanceTimersByTime(LONG_PRESS_MS * 2));
    expect(screen.queryByRole('menu')).not.toBeInTheDocument();

    fireEvent.pointerDown(link(), { pointerType: 'touch', isPrimary: true });
    act(() => vi.advanceTimersByTime(LONG_PRESS_MS / 2));
    fireEvent.pointerUp(link(), { pointerType: 'touch', isPrimary: true });
    act(() => vi.advanceTimersByTime(LONG_PRESS_MS));
    expect(screen.queryByRole('menu')).not.toBeInTheDocument();
    expect(fireEvent.click(link(), { detail: 1 })).toBe(true);
    expect(props.onRead).toHaveBeenCalledTimes(1);
  });

  it('forget a press once it ends, so a later click with no pointerdown is a click', () => {
    vi.useFakeTimers();
    const props = actions();
    render(<TaskRow row={ROW} {...props} />);
    fireEvent.pointerDown(link(), { pointerType: 'touch', isPrimary: true });
    act(() => vi.advanceTimersByTime(LONG_PRESS_MS));
    fireEvent.pointerUp(link(), { pointerType: 'touch', isPrimary: true });
    act(() => vi.advanceTimersByTime(1000));
    expect(fireEvent.click(link(), { detail: 1 })).toBe(true);
    expect(props.onRead).toHaveBeenCalledTimes(1);
  });

  it('do not open while the row is archiving or pinning', () => {
    vi.useFakeTimers();
    render(<TaskRow row={ROW} {...actions()} archiving={ROW.key} />);
    fireEvent.pointerDown(link(), { pointerType: 'touch', isPrimary: true });
    act(() => vi.advanceTimersByTime(LONG_PRESS_MS));
    expect(screen.queryByRole('menu')).not.toBeInTheDocument();
  });
});

describe('row actions with a mouse on a wide screen', () => {
  beforeEach(() => compactScreen(false));

  it('put Pin and Archive in More’s menu too, before permanent deletion', () => {
    const props = actions();
    render(<TaskRow row={ROW} {...props} />);
    fireEvent.click(more());
    expect(items()).toEqual(['Pin task', 'Archive task', 'Permanently delete…']);
    fireEvent.click(screen.getByRole('menuitem', { name: 'Archive task' }));
    expect(props.onArchive).toHaveBeenCalledWith(ROW.key, JOB.id, ROW.jobIds);
    expect(more()).toHaveFocus();
  });

  it('leave a held or right-clicked mouse to the browser', () => {
    vi.useFakeTimers();
    render(<TaskRow row={ROW} {...actions()} />);
    fireEvent.pointerDown(link(), { pointerType: 'mouse', isPrimary: true });
    act(() => vi.advanceTimersByTime(LONG_PRESS_MS * 2));
    expect(screen.queryByRole('menu')).not.toBeInTheDocument();
    expect(fireEvent.contextMenu(link())).toBe(true);
    expect(screen.queryByRole('menu')).not.toBeInTheDocument();
  });

  it('leave a touch or pen press to the browser too: More shows on hover and focus', () => {
    vi.useFakeTimers();
    const props = actions();
    render(<TaskRow row={ROW} {...props} />);
    for (const pointerType of ['touch', 'pen']) {
      fireEvent.pointerDown(link(), { pointerType, isPrimary: true });
      act(() => vi.advanceTimersByTime(LONG_PRESS_MS * 2));
      expect(screen.queryByRole('menu')).not.toBeInTheDocument();
      expect(fireEvent.touchEnd(link())).toBe(true);
      fireEvent.pointerUp(link(), { pointerType, isPrimary: true });
      expect(fireEvent.click(link(), { detail: 1 })).toBe(true);
      expect(fireEvent.contextMenu(link())).toBe(true);
    }
    expect(screen.queryByRole('menu')).not.toBeInTheDocument();
    expect(props.onRead).toHaveBeenCalledTimes(2);
  });
});
