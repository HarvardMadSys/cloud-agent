// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';
import {
  act,
  cleanup,
  fireEvent,
  render,
  renderHook,
  screen,
  within,
} from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import {
  TranscriptPresentationControl,
  changesMode,
  forgetRememberedDefaults,
  transcriptPresentationDefaultKey,
  transcriptPresentationTaskKey,
  useTranscriptPresentation,
  type TranscriptPresentationState,
} from './transcriptPresentation';

beforeEach(() => {
  localStorage.clear();
  forgetRememberedDefaults();
});
afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
});

function DisplayControl({ user = 'alice', thread = 'thread' }: { user?: string; thread?: string }) {
  const [value, onChange] = useTranscriptPresentation(user, thread);
  return <TranscriptPresentationControl value={value} onChange={onChange} />;
}

const state = (
  mode: TranscriptPresentationState['mode'],
  defaultMode: TranscriptPresentationState['mode'],
  taskOnly: boolean,
): TranscriptPresentationState => ({ mode, defaultMode, taskOnly });

describe('activity display menu', () => {
  it('explains the modes and updates the current selection without leaving chat', () => {
    render(<DisplayControl />);
    const trigger = screen.getByRole('button', { name: 'Activity: Standard' });
    fireEvent.click(trigger);
    expect(screen.getByRole('menu', { name: 'Show in chat' })).toBeInTheDocument();
    for (const [name, description] of [
      ['Compact', 'Results, and anything that needs you.'],
      ['Standard', 'Every step in one line.'],
      ['Detailed', 'Steps with commands, output and diffs.'],
    ]) {
      const level = screen.getByRole('menuitemradio', { name });
      expect(level).toHaveAccessibleDescription(description);
      // Its name is all the row shows.
      expect(level).toHaveAttribute('title', description);
      expect(within(level).getByText(description)).not.toBeVisible();
    }
    expect(screen.getByRole('menuitemradio', { name: 'Standard' })).toHaveFocus();
    fireEvent.click(screen.getByRole('menuitemradio', { name: 'Detailed' }));
    expect(trigger).toHaveAccessibleName('Activity: Detailed');
    expect(trigger).toHaveFocus();
    expect(screen.queryByRole('menu')).not.toBeInTheDocument();
    fireEvent.click(trigger);
    expect(screen.getByRole('menuitemradio', { name: 'Detailed' })).toHaveAttribute(
      'aria-checked',
      'true',
    );
    expect(screen.getByRole('menuitemradio', { name: 'Detailed' })).toHaveFocus();
  });

  it('supports keyboard navigation and consumes Escape before run cancellation', () => {
    render(<DisplayControl />);
    const trigger = screen.getByRole('button', { name: 'Activity: Standard' });
    fireEvent.keyDown(trigger, { key: 'ArrowDown' });
    const menu = screen.getByRole('menu');
    // The shared trigger contract opens ArrowDown on the first row.
    expect(screen.getByRole('menuitemradio', { name: 'Compact' })).toHaveFocus();
    fireEvent.keyDown(menu, { key: 'ArrowDown' });
    expect(screen.getByRole('menuitemradio', { name: 'Standard' })).toHaveFocus();
    fireEvent.keyDown(menu, { key: 'ArrowDown' });
    expect(screen.getByRole('menuitemradio', { name: 'Detailed' })).toHaveFocus();
    fireEvent.keyDown(menu, { key: 'ArrowDown' });
    expect(screen.getByRole('menuitemcheckbox', { name: 'This task only' })).toHaveFocus();
    fireEvent.keyDown(menu, { key: 'ArrowDown' });
    expect(screen.getByRole('menuitemradio', { name: 'Compact' })).toHaveFocus();
    fireEvent.keyDown(menu, { key: 'End' });
    expect(screen.getByRole('menuitemcheckbox', { name: 'This task only' })).toHaveFocus();
    fireEvent.keyDown(menu, { key: 'Home' });
    expect(screen.getByRole('menuitemradio', { name: 'Compact' })).toHaveFocus();
    fireEvent.keyDown(menu, { key: 'ArrowUp' });
    expect(screen.getByRole('menuitemcheckbox', { name: 'This task only' })).toHaveFocus();

    const cancelRun = vi.fn();
    window.addEventListener('keydown', cancelRun);
    try {
      fireEvent.keyDown(document.activeElement!, { key: 'Escape' });
      expect(cancelRun).not.toHaveBeenCalled();
      expect(screen.queryByRole('menu')).not.toBeInTheDocument();
      expect(trigger).toHaveFocus();
      fireEvent.keyDown(trigger, { key: 'Escape' });
      expect(cancelRun).toHaveBeenCalledOnce();
    } finally {
      window.removeEventListener('keydown', cancelRun);
    }
  });

  it('dismisses on outside interaction and returns Tab navigation to the trigger', () => {
    render(
      <>
        <DisplayControl />
        <button type="button">Next control</button>
      </>,
    );
    const trigger = screen.getByRole('button', { name: 'Activity: Standard' });
    fireEvent.click(trigger);
    fireEvent.pointerDown(screen.getByRole('button', { name: 'Next control' }));
    expect(screen.queryByRole('menu')).not.toBeInTheDocument();
    fireEvent.click(trigger);
    fireEvent.keyDown(screen.getByRole('menu'), { key: 'Tab' });
    expect(screen.queryByRole('menu')).not.toBeInTheDocument();
    expect(trigger).toHaveFocus();
    fireEvent.click(trigger);
    act(() => screen.getByRole('button', { name: 'Next control' }).focus());
    expect(screen.queryByRole('menu')).not.toBeInTheDocument();
  });
});

describe('a task without its own level follows the default', () => {
  it('opens on Standard, and keeps a level the account or the task chose before', () => {
    const shown = (user: string, thread: string) =>
      renderHook(() => useTranscriptPresentation(user, thread)).result.current[0];
    expect(shown('alice', 'first')).toEqual(state('standard', 'standard', false));
    localStorage.setItem(transcriptPresentationDefaultKey('alice'), 'compact');
    localStorage.setItem(transcriptPresentationTaskKey('alice', 'second'), 'detailed');
    localStorage.setItem(transcriptPresentationTaskKey('bob', 'first'), 'compact');
    expect(shown('alice', 'first')).toEqual(state('compact', 'compact', false));
    expect(shown('alice', 'second')).toEqual(state('detailed', 'compact', true));
    expect(shown('bob', 'first')).toEqual(state('compact', 'standard', true));
  });

  it('explains the rule and keeps a level for this task only from the menu', () => {
    render(<DisplayControl thread="first" />);
    const trigger = screen.getByRole('button', { name: 'Activity: Standard' });
    fireEvent.click(trigger);
    const taskOnly = screen.getByRole('menuitemcheckbox', { name: 'This task only' });
    expect(taskOnly).toHaveAttribute('aria-checked', 'false');
    expect(taskOnly).toHaveAccessibleDescription('Your choice sets the default for all tasks.');
    fireEvent.click(screen.getByRole('menuitemradio', { name: 'Compact' }));
    expect(localStorage.getItem(transcriptPresentationDefaultKey('alice'))).toBe('compact');

    fireEvent.click(trigger);
    const reopened = screen.getByRole('menuitemcheckbox', { name: 'This task only' });
    fireEvent.click(reopened);
    // Checking the box keeps the menu open, so the task's own level comes next.
    expect(reopened).toHaveAttribute('aria-checked', 'true');
    expect(reopened).toHaveAccessibleDescription('Other tasks use your default: Compact.');
    fireEvent.click(screen.getByRole('menuitemradio', { name: 'Detailed' }));
    expect(trigger).toHaveAccessibleName('Activity: Detailed');
    expect(localStorage.getItem(transcriptPresentationDefaultKey('alice'))).toBe('compact');
    expect(localStorage.getItem(transcriptPresentationTaskKey('alice', 'first'))).toBe('detailed');

    fireEvent.click(trigger);
    fireEvent.click(screen.getByRole('menuitemcheckbox', { name: 'This task only' }));
    expect(trigger).toHaveAccessibleName('Activity: Compact');
    expect(screen.getByRole('menuitemradio', { name: 'Compact' })).toHaveAttribute(
      'aria-checked',
      'true',
    );
    expect(localStorage.getItem(transcriptPresentationTaskKey('alice', 'first'))).toBeNull();
  });

  it('carries a level chosen in one task to every task without its own', () => {
    const { result, rerender } = renderHook(
      ({ user, thread }) => useTranscriptPresentation(user, thread),
      { initialProps: { user: 'alice', thread: 'first' } },
    );
    expect(result.current[0]).toEqual(state('standard', 'standard', false));
    act(() => result.current[1]({ mode: 'compact' }));
    expect(result.current[0]).toEqual(state('compact', 'compact', false));
    rerender({ user: 'alice', thread: 'second' });
    expect(result.current[0]).toEqual(state('compact', 'compact', false));
    act(() => result.current[1]({ mode: 'detailed' }));
    rerender({ user: 'alice', thread: 'first' });
    expect(result.current[0]).toEqual(state('detailed', 'detailed', false));
    expect(localStorage.getItem(transcriptPresentationTaskKey('alice', 'first'))).toBeNull();
    expect(localStorage.getItem(transcriptPresentationTaskKey('alice', 'second'))).toBeNull();
  });

  it('keeps a task with its own level apart from later defaults until it is cleared', () => {
    const { result, rerender } = renderHook(
      ({ user, thread }) => useTranscriptPresentation(user, thread),
      { initialProps: { user: 'alice', thread: 'first' } },
    );
    act(() => result.current[1]({ mode: 'compact' }));
    act(() => result.current[1]({ taskOnly: true }));
    expect(result.current[0]).toEqual(state('compact', 'compact', true));
    act(() => result.current[1]({ mode: 'detailed' }));
    expect(result.current[0]).toEqual(state('detailed', 'compact', true));

    rerender({ user: 'alice', thread: 'second' });
    expect(result.current[0]).toEqual(state('compact', 'compact', false));
    act(() => result.current[1]({ mode: 'standard' }));
    rerender({ user: 'alice', thread: 'first' });
    expect(result.current[0]).toEqual(state('detailed', 'standard', true));

    act(() => result.current[1]({ taskOnly: false }));
    expect(result.current[0]).toEqual(state('standard', 'standard', false));
    rerender({ user: 'alice', thread: 'second' });
    rerender({ user: 'alice', thread: 'first' });
    expect(result.current[0]).toEqual(state('standard', 'standard', false));
  });

  it("keeps each account's default and task levels to that account", () => {
    const { result, rerender } = renderHook(
      ({ user, thread }) => useTranscriptPresentation(user, thread),
      { initialProps: { user: 'alice', thread: 'shared' } },
    );
    act(() => result.current[1]({ mode: 'compact' }));
    act(() => result.current[1]({ taskOnly: true }));
    act(() => result.current[1]({ mode: 'detailed' }));
    const staleUpdate = result.current[1];

    rerender({ user: 'bob', thread: 'shared' });
    expect(result.current[0]).toEqual(state('standard', 'standard', false));
    act(() => staleUpdate({ mode: 'compact' }));
    expect(result.current[0]).toEqual(state('standard', 'standard', false));
    act(() => result.current[1]({ mode: 'detailed' }));
    rerender({ user: 'bob', thread: 'other' });
    expect(result.current[0]).toEqual(state('detailed', 'detailed', false));

    rerender({ user: 'alice', thread: 'other' });
    expect(result.current[0]).toEqual(state('compact', 'compact', false));
    rerender({ user: 'alice', thread: 'shared' });
    expect(result.current[0]).toEqual(state('detailed', 'compact', true));
  });

  it('follows a default another window changes, except in a task with its own', () => {
    const first = renderHook(() => useTranscriptPresentation('alice', 'first'));
    const second = renderHook(() => useTranscriptPresentation('alice', 'second'));
    act(() => second.result.current[1]({ taskOnly: true }));
    const key = transcriptPresentationDefaultKey('alice');
    act(() => {
      localStorage.setItem(key, 'compact');
      window.dispatchEvent(new StorageEvent('storage', { key, newValue: 'compact' }));
    });
    expect(first.result.current[0]).toEqual(state('compact', 'compact', false));
    expect(second.result.current[0]).toEqual(state('standard', 'compact', true));
  });

  it('cannot collide when identifiers contain delimiter punctuation', () => {
    expect(transcriptPresentationTaskKey('a.b', 'c')).not.toBe(
      transcriptPresentationTaskKey('a', 'b.c'),
    );
    expect(transcriptPresentationTaskKey('a:b', 'c')).not.toBe(
      transcriptPresentationTaskKey('a', 'b:c'),
    );
    expect(transcriptPresentationDefaultKey('a:b')).not.toBe(transcriptPresentationDefaultKey('a'));
  });

  it('uses the default for malformed values and still changes mode with blocked storage', () => {
    localStorage.setItem(transcriptPresentationDefaultKey('alice'), 'not-a-mode');
    localStorage.setItem(transcriptPresentationTaskKey('alice', 'thread'), 'not-a-mode');
    const { result } = renderHook(() => useTranscriptPresentation('alice', 'thread'));
    expect(result.current[0]).toEqual(state('standard', 'standard', false));
    vi.spyOn(Storage.prototype, 'setItem').mockImplementation(() => {
      throw new Error('blocked');
    });
    act(() => result.current[1]({ mode: 'detailed' }));
    expect(result.current[0]).toEqual(state('detailed', 'detailed', false));
  });

  it('carries the default to the next task when storage blocks writes', () => {
    vi.spyOn(Storage.prototype, 'setItem').mockImplementation(() => {
      throw new Error('blocked');
    });
    const { result, rerender } = renderHook(
      ({ thread }) => useTranscriptPresentation('alice', thread),
      { initialProps: { thread: 'a' } },
    );
    act(() => result.current[1]({ mode: 'compact' }));
    rerender({ thread: 'b' });
    expect(result.current[0]).toEqual(state('compact', 'compact', false));
  });

  it('holds the reading position only when the shown level changes', () => {
    expect(changesMode(state('compact', 'compact', false), { taskOnly: true })).toBe(false);
    expect(changesMode(state('compact', 'compact', false), { mode: 'compact' })).toBe(false);
    expect(changesMode(state('compact', 'compact', false), { mode: 'detailed' })).toBe(true);
    expect(changesMode(state('detailed', 'compact', true), { taskOnly: false })).toBe(true);
    expect(changesMode(state('compact', 'compact', true), { taskOnly: false })).toBe(false);
  });
});
