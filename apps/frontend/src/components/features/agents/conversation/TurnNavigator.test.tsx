// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';

import { act, cleanup, fireEvent, render, screen, within } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';

import type { ConversationTurnNavigationEntry } from './conversationTurnNavigation';
import { pushLayer } from '@/components/ui/escapeLayers';
import { BackToBottom, TurnRail } from './TurnNavigator';

function entry(
  key: string,
  displayNo: number,
  overrides: Partial<ConversationTurnNavigationEntry> = {},
): ConversationTurnNavigationEntry {
  return {
    key,
    displayNo,
    promptPreview: `Question ${displayNo}`,
    responsePreview: `Answer ${displayNo}`,
    ...overrides,
  };
}

const ENTRIES = [entry('t1', 1), entry('t2', 2), entry('t3', 3, { state: 'running' })];

afterEach(cleanup);

describe('TurnRail', () => {
  it('stays out of the way when there is only one turn to navigate', () => {
    render(<TurnRail entries={[entry('t1', 1)]} activeKey="t1" onNavigate={vi.fn()} />);
    expect(screen.queryByRole('navigation')).not.toBeInTheDocument();
  });

  it('puts one named mark on the rail per turn and reports only the turn a mark addresses', () => {
    const onNavigate = vi.fn();
    render(<TurnRail entries={ENTRIES} activeKey="t2" onNavigate={onNavigate} />);
    const rail = screen.getByRole('navigation', { name: 'Runs in this task' });
    expect(within(rail).getAllByRole('button')).toHaveLength(3);
    expect(within(rail).getByRole('button', { name: 'Go to run 2' })).toHaveAttribute(
      'aria-current',
      'true',
    );
    expect(within(rail).getByRole('button', { name: 'Go to run 1' })).not.toHaveAttribute(
      'aria-current',
    );

    fireEvent.click(screen.getByRole('button', { name: 'Go to run 3' }));
    expect(onNavigate).toHaveBeenCalledTimes(1);
    expect(onNavigate).toHaveBeenCalledWith('t3');
  });

  it('names an automatic goal round in place of the platform’s prompt', () => {
    const round = entry('t2', 2, { goalRound: 4, promptPreview: '<goal_round kind="work"' });
    render(<TurnRail entries={[ENTRIES[0], round]} activeKey="t1" onNavigate={vi.fn()} />);
    fireEvent.focus(screen.getByRole('button', { name: 'Go to run 2' }));
    expect(screen.getByRole('tooltip')).toHaveTextContent('Goal round 4 · automatic');
    expect(screen.getByRole('tooltip')).toHaveTextContent('Answer 2');
    expect(screen.getByRole('tooltip')).not.toHaveTextContent('goal_round');
  });

  it('associates a focused turn with its preview without moving the transcript', () => {
    const onNavigate = vi.fn();
    render(<TurnRail entries={ENTRIES} activeKey="t1" onNavigate={onNavigate} />);
    const mark = screen.getByRole('button', { name: 'Go to run 3' });
    fireEvent.focus(mark);
    const preview = screen.getByRole('tooltip');
    expect(mark).toHaveAttribute('aria-describedby', preview.id);
    expect(preview).toHaveTextContent('Question 3');
    expect(preview).toHaveTextContent('Answer 3');
    expect(preview).toHaveTextContent('Running');
    expect(onNavigate).not.toHaveBeenCalled();
  });

  it('walks a single tab stop with the arrow keys and keeps navigation for a commit', () => {
    const onNavigate = vi.fn();
    render(<TurnRail entries={ENTRIES} activeKey="t1" onNavigate={onNavigate} />);
    const marks = screen.getAllByRole('button');
    fireEvent.focus(marks[2]);
    const tabbable = marks.filter((mark) => mark.getAttribute('tabindex') === '0');
    expect(tabbable).toHaveLength(1);
    expect(tabbable[0]).toHaveAccessibleName('Go to run 3');

    act(() => marks[0].focus());
    fireEvent.keyDown(marks[0], { key: 'ArrowDown' });
    expect(marks[1]).toHaveFocus();
    expect(onNavigate).not.toHaveBeenCalled();
    fireEvent.keyDown(marks[1], { key: 'End' });
    expect(marks[2]).toHaveFocus();
    fireEvent.keyDown(marks[2], { key: 'Home' });
    expect(marks[0]).toHaveFocus();
    fireEvent.keyDown(marks[0], { key: 'ArrowUp' });
    expect(marks[0]).toHaveFocus();
    // Alt and an arrow are the browser's Back and Forward.
    expect(fireEvent.keyDown(marks[0], { key: 'ArrowRight', altKey: true })).toBe(true);
    expect(marks[0]).toHaveFocus();
  });

  it('leaves the tab stop alone while the rail itself holds focus', () => {
    // Moving the tab stop with the reading position would silently unfocus the mark the reader
    // arrowed to.
    const { rerender } = render(<TurnRail entries={ENTRIES} activeKey="t1" onNavigate={vi.fn()} />);
    const marks = screen.getAllByRole('button');
    marks[0].focus();
    fireEvent.keyDown(marks[0], { key: 'ArrowDown' });
    expect(marks[1]).toHaveFocus();

    rerender(<TurnRail entries={ENTRIES} activeKey="t3" onNavigate={vi.fn()} />);
    expect(marks[1]).toHaveFocus();
    expect(marks[1]).toHaveAttribute('tabindex', '0');

    // Arrow keys still move from the mark the reader is on, not from the new
    // reading position.
    fireEvent.keyDown(marks[1], { key: 'ArrowDown' });
    expect(marks[2]).toHaveFocus();
  });

  it('keeps one tab stop when the list shrinks under the focus index', () => {
    const { rerender } = render(<TurnRail entries={ENTRIES} activeKey="t1" onNavigate={vi.fn()} />);
    const marks = screen.getAllByRole('button');
    marks[2].focus();

    rerender(<TurnRail entries={ENTRIES.slice(0, 2)} activeKey="t1" onNavigate={vi.fn()} />);
    const remaining = screen.getAllByRole('button');
    expect(remaining.filter((mark) => mark.getAttribute('tabindex') === '0')).toHaveLength(1);
  });

  it('closes a hovered preview on Escape without letting the key escape', () => {
    // Escape stops the running task everywhere else in this view.
    const onStop = vi.fn();
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.key === 'Escape' && !event.defaultPrevented) onStop();
    };
    window.addEventListener('keydown', onKeyDown);
    try {
      render(<TurnRail entries={ENTRIES} activeKey="t1" onNavigate={vi.fn()} />);
      fireEvent.pointerOver(screen.getByRole('button', { name: 'Go to run 2' }));
      expect(screen.getByRole('tooltip')).toBeInTheDocument();

      fireEvent.keyDown(document, { key: 'Escape' });

      expect(screen.queryByRole('tooltip')).not.toBeInTheDocument();
      expect(onStop).not.toHaveBeenCalled();
    } finally {
      window.removeEventListener('keydown', onKeyDown);
    }
  });

  it('closes before a part of a pane that began to use Escape after it, such as a side run', () => {
    render(<TurnRail entries={ENTRIES} activeKey="t1" onNavigate={vi.fn()} />);
    fireEvent.pointerOver(screen.getByRole('button', { name: 'Go to run 2' }));
    const stop = vi.fn();
    const remove = pushLayer({ level: 'part', take: stop });
    try {
      fireEvent.keyDown(document.body, { key: 'Escape' });
      expect(screen.queryByRole('tooltip')).not.toBeInTheDocument();
      expect(stop).not.toHaveBeenCalled();
      fireEvent.keyDown(document.body, { key: 'Escape' });
      expect(stop).toHaveBeenCalledTimes(1);
    } finally {
      remove();
    }
  });

  it('leaves the preview open when an open panel has taken Escape', () => {
    const take = (event: KeyboardEvent) => event.preventDefault();
    document.body.addEventListener('keydown', take);
    try {
      render(<TurnRail entries={ENTRIES} activeKey="t1" onNavigate={vi.fn()} />);
      fireEvent.pointerOver(screen.getByRole('button', { name: 'Go to run 2' }));

      fireEvent.keyDown(document.body, { key: 'Escape' });
      expect(screen.getByRole('tooltip')).toBeInTheDocument();
    } finally {
      document.body.removeEventListener('keydown', take);
    }
  });

  it('does not claim Escape once the preview has gone', () => {
    vi.useFakeTimers();
    const onStop = vi.fn();
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.key === 'Escape' && !event.defaultPrevented) onStop();
    };
    window.addEventListener('keydown', onKeyDown);
    try {
      render(<TurnRail entries={ENTRIES} activeKey="t1" onNavigate={vi.fn()} />);
      const mark = screen.getByRole('button', { name: 'Go to run 2' });
      fireEvent.pointerOver(mark);
      fireEvent.pointerOut(mark, { relatedTarget: document.body });
      act(() => {
        vi.advanceTimersByTime(500);
      });
      expect(screen.queryByRole('tooltip')).not.toBeInTheDocument();

      fireEvent.keyDown(document, { key: 'Escape' });
      expect(onStop).toHaveBeenCalledTimes(1);
    } finally {
      window.removeEventListener('keydown', onKeyDown);
      vi.useRealTimers();
    }
  });

  it('closes the preview within 100ms after the pointer leaves the rail', () => {
    vi.useFakeTimers();
    try {
      render(<TurnRail entries={ENTRIES} activeKey="t1" onNavigate={vi.fn()} />);
      const mark = screen.getByRole('button', { name: 'Go to run 2' });
      fireEvent.pointerOver(mark);
      fireEvent.pointerOut(mark, { relatedTarget: document.body });
      expect(screen.getByRole('tooltip')).toBeInTheDocument();
      act(() => {
        vi.advanceTimersByTime(100);
      });
      expect(screen.queryByRole('tooltip')).not.toBeInTheDocument();
    } finally {
      vi.useRealTimers();
    }
  });

  it('keeps the preview while the pointer crosses to the card', () => {
    // The card is not a child of the mark, so reaching it is a leave followed by an enter.
    vi.useFakeTimers();
    try {
      render(<TurnRail entries={ENTRIES} activeKey="t1" onNavigate={vi.fn()} />);
      const mark = screen.getByRole('button', { name: 'Go to run 2' });
      fireEvent.pointerOver(mark);
      fireEvent.pointerOut(mark, { relatedTarget: document.body });

      const card = screen.getByRole('tooltip');
      fireEvent.pointerOver(card);
      act(() => {
        vi.advanceTimersByTime(500);
      });

      expect(screen.getByRole('tooltip')).toHaveTextContent('Question 2');
    } finally {
      vi.useRealTimers();
    }
  });
});

describe('BackToBottom', () => {
  it('offers the way back, and says when there is something new', () => {
    const onReturn = vi.fn();
    const { rerender } = render(<BackToBottom hasNewContent={false} onReturn={onReturn} />);
    expect(screen.getByRole('button', { name: /Back to bottom/ })).toBeInTheDocument();
    rerender(<BackToBottom hasNewContent onReturn={onReturn} />);
    const button = screen.getByRole('button', { name: /New content/ });
    fireEvent.click(button);
    expect(onReturn).toHaveBeenCalledTimes(1);
  });

  it('names its dot: new content below', () => {
    const { rerender } = render(<BackToBottom hasNewContent={false} onReturn={vi.fn()} />);
    expect(screen.queryByTitle('New content below')).not.toBeInTheDocument();
    rerender(<BackToBottom hasNewContent onReturn={vi.fn()} />);
    expect(
      screen.getByRole('button', { name: 'Back to bottom · New content below' }),
    ).toBeInTheDocument();
    expect(screen.getByTitle('New content below')).toHaveClass('bg-crimson');
  });
});
