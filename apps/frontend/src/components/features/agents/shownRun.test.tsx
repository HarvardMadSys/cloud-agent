// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';

import { act, cleanup, render, screen } from '@testing-library/react';
import { afterEach, describe, expect, it } from 'vitest';

import { showRun, type ShownRun } from './shownRun';
import { ConversationStatusIcon } from './sidebar/ConversationStatusIcon';

// The sidebar row of the conversation the task page shows reads the page's
// turn, so the row and the page show a run's end together.

const listed: ShownRun = {
  id: 'turn-2',
  threadId: 'thread',
  turnNo: 2,
  state: 'running',
  conversationState: 'running',
};

/** What each test showed, withdrawn after it. */
const withdrawals: (() => void)[] = [];
function show(run: ShownRun): () => void {
  let withdraw = () => {};
  act(() => {
    withdraw = showRun(run);
  });
  withdrawals.push(withdraw);
  return () => act(withdraw);
}

afterEach(() => {
  cleanup();
  withdrawals.splice(0).forEach((withdraw) => withdraw());
});

/**
 * The state the row says: the mark's name, or the hidden text of a row at
 * rest, which carries no mark.
 */
const said = () =>
  screen.queryByRole('img')?.getAttribute('aria-label') ??
  document.querySelector('.sr-only')?.textContent;

describe('the open conversation’s sidebar icon', () => {
  it('shows the page’s turn while the page shows it, and its own list’s after', () => {
    render(<ConversationStatusIcon job={listed} />);
    expect(said()).toBe('Running');

    // The page read the end of the run before the list did.
    const withdraw = show({ ...listed, state: 'needs_review', conversationState: 'idle' });
    expect(said()).toBe('Done');

    // The page leaves: the list's own reading again.
    withdraw();
    expect(said()).toBe('Running');
  });

  it('takes its own list’s reading of the same turn once the list has the turn ended', () => {
    // The page's stream stalled with the turn running; the list read its end.
    show(listed);
    const { rerender } = render(
      <ConversationStatusIcon
        job={{ ...listed, state: 'needs_review', conversationState: 'idle' }}
      />,
    );
    expect(said()).toBe('Done');
    rerender(
      <ConversationStatusIcon job={{ ...listed, state: 'failed', conversationState: 'failed' }} />,
    );
    expect(said()).toBe('Failed');
    // A list that has not read the end yet still follows the page.
    rerender(<ConversationStatusIcon job={{ ...listed, state: 'queued' }} />);
    expect(said()).toBe('Running');
  });

  it('keeps its own list’s reading when the list has read a later turn than the page shows', () => {
    render(<ConversationStatusIcon job={listed} />);
    show({ ...listed, id: 'turn-1', turnNo: 1, state: 'cancelled', conversationState: 'idle' });
    expect(said()).toBe('Running');
  });

  it('takes a later turn the page already shows', () => {
    render(
      <ConversationStatusIcon job={{ ...listed, state: 'done', conversationState: 'idle' }} />,
    );
    expect(said()).toBe('Done');
    show({ ...listed, id: 'turn-3', turnNo: 3, state: 'queued', conversationState: 'queued' });
    expect(said()).toBe('Queued');
  });

  it('leaves other conversations’ rows alone', () => {
    render(<ConversationStatusIcon job={{ ...listed, threadId: 'other' }} />);
    show({ ...listed, state: 'failed', conversationState: 'failed' });
    expect(said()).toBe('Running');
  });
});
