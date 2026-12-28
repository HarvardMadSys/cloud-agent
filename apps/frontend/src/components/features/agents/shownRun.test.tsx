// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';

import { act, cleanup, render, screen } from '@testing-library/react';
import { afterEach, describe, expect, it } from 'vitest';

import { showRun, type ShownRun } from './shownRun';
import { ConversationStatusIcon } from './sidebar/ConversationStatusIcon';

const listed: ShownRun = {
  id: 'turn-2',
  threadId: 'thread',
  turnNo: 2,
  state: 'running',
  conversationState: 'running',
};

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

const icon = () => screen.getByRole('img');
/** A turn that is done has no mark, only its words. */
const expectDone = () => {
  expect(screen.queryByRole('img')).not.toBeInTheDocument();
  expect(screen.getByText('Done')).toBeInTheDocument();
};

describe('the open conversation’s sidebar icon', () => {
  it('shows the page’s turn while the page shows it, and its own list’s after', () => {
    render(<ConversationStatusIcon job={listed} />);
    expect(icon()).toHaveAccessibleName('Running');

    const withdraw = show({ ...listed, state: 'needs_review', conversationState: 'idle' });
    expectDone();

    withdraw();
    expect(icon()).toHaveAccessibleName('Running');
  });

  it('follows the page’s turn as it waits for a sign-in and goes on', () => {
    render(<ConversationStatusIcon job={listed} />);
    show({ ...listed, signInWait: true });
    expect(icon()).toHaveAccessibleName('Waiting for sign-in');
    show(listed);
    expect(icon()).toHaveAccessibleName('Running');
  });

  it('takes its own list’s reading of the same turn once the list has the turn ended', () => {
    // The page's stream stalled with the turn running; the list read its end.
    show(listed);
    const { rerender } = render(
      <ConversationStatusIcon
        job={{ ...listed, state: 'needs_review', conversationState: 'idle' }}
      />,
    );
    expectDone();
    rerender(
      <ConversationStatusIcon job={{ ...listed, state: 'failed', conversationState: 'failed' }} />,
    );
    expect(icon()).toHaveAccessibleName('Failed');
    rerender(<ConversationStatusIcon job={{ ...listed, state: 'queued' }} />);
    expect(icon()).toHaveAccessibleName('Running');
  });

  it('keeps its own list’s reading when the list has read a later turn than the page shows', () => {
    render(<ConversationStatusIcon job={listed} />);
    show({ ...listed, id: 'turn-1', turnNo: 1, state: 'cancelled', conversationState: 'idle' });
    expect(icon()).toHaveAccessibleName('Running');
  });

  it('takes a later turn the page already shows', () => {
    render(
      <ConversationStatusIcon job={{ ...listed, state: 'done', conversationState: 'idle' }} />,
    );
    expectDone();
    show({ ...listed, id: 'turn-3', turnNo: 3, state: 'queued', conversationState: 'queued' });
    expect(icon()).toHaveAccessibleName('Queued');
  });

  it('leaves other conversations’ rows alone', () => {
    render(<ConversationStatusIcon job={{ ...listed, threadId: 'other' }} />);
    show({ ...listed, state: 'failed', conversationState: 'failed' });
    expect(icon()).toHaveAccessibleName('Running');
  });
});
