// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';

import { cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import * as api from '@/lib/api/compute';
import type { ComputeOperation } from '@/lib/api/compute';
import { APIError } from '@/lib/utils/errors';
import { operationFields } from '@/test/compute';

import OperationActions from './OperationActions';

vi.mock('@/lib/api/compute', () => ({
  actOnComputeOperation: vi.fn(),
  cancelMoveAndDeleteCopy: vi.fn(),
}));

function move(over: Partial<ComputeOperation> = {}): ComputeOperation {
  return {
    ...operationFields,
    id: 'move-a',
    request_id: 'request-a',
    kind: 'rotate',
    allocation_id: 'server-a',
    state: 'blocked',
    step: 'draining',
    message: '',
    created_at: '2026-12-23T01:00:00Z',
    updated_at: '2026-12-23T02:00:00Z',
    allowed_actions: ['retry', 'cancel'],
    blocked_reasons: [],
    ...over,
  };
}

const onOperation = vi.fn();
const onRefused = vi.fn();
const actions = (operation: ComputeOperation) => (
  <OperationActions
    titleId="title"
    operation={operation}
    server="birch"
    onOperation={onOperation}
    onRefused={onRefused}
  />
);
const press = (name: string) => fireEvent.click(screen.getByRole('button', { name }));
const question = () => screen.queryByRole('dialog', { name: /delete the copy/ });

beforeEach(() => vi.clearAllMocks());
afterEach(cleanup);

describe('the actions of an operation', () => {
  it('cancels at once when nothing is deleted', async () => {
    const cancelled = move({ state: 'cancelled', allowed_actions: [] });
    vi.mocked(api.actOnComputeOperation).mockResolvedValue({ operation: cancelled });
    render(actions(move({ state: 'waiting', cancel_acknowledgement: null })));

    press('Cancel');

    await waitFor(() => expect(onOperation).toHaveBeenCalledWith(cancelled));
    expect(question()).toBeNull();
    expect(api.actOnComputeOperation).toHaveBeenCalledWith('move-a', 'cancel');
  });

  it.each([
    ['source_ended_copy_kept', 'The old server has ended.'],
    ['source_silent_copy_kept', 'The old server did not answer, or no longer lists every sandbox.'],
  ] as const)('names the copy that a cancel deletes after %s', async (reason, why) => {
    const cancelled = move({ state: 'cancelled', allowed_actions: [] });
    vi.mocked(api.cancelMoveAndDeleteCopy).mockResolvedValue({ operation: cancelled });
    render(actions(move({ cancel_acknowledgement: reason })));

    press('Cancel');
    expect(question()).toHaveAccessibleName('Cancel the move of birch and delete the copy?');
    expect(question()).toHaveTextContent(why);
    expect(question()).toHaveTextContent('deletes that copy');
    press('Keep the copy');
    await waitFor(() => expect(question()).toBeNull());
    expect(api.cancelMoveAndDeleteCopy).not.toHaveBeenCalled();

    press('Cancel');
    fireEvent.click(
      within(question()!).getByRole('button', { name: 'Cancel move and delete copy' }),
    );
    await waitFor(() => expect(onOperation).toHaveBeenCalledWith(cancelled));
    expect(api.cancelMoveAndDeleteCopy).toHaveBeenCalledExactlyOnceWith('move-a', reason);
    expect(api.actOnComputeOperation).not.toHaveBeenCalled();
  });

  it('asks the same question of a move whose server has no record here', () => {
    render(
      <OperationActions
        titleId="title"
        operation={move({ cancel_acknowledgement: 'source_ended_copy_kept' })}
        onOperation={onOperation}
        onRefused={onRefused}
      />,
    );
    press('Cancel');
    expect(question()).toHaveAccessibleName('Cancel the move and delete the copy?');
  });

  it('asks once the move it showed has stopped to keep the copy', async () => {
    const refusal = 'Cancelling the move deletes that copy.';
    vi.mocked(api.actOnComputeOperation).mockRejectedValue(
      new APIError('rotation_copy_unacknowledged', refusal, 409),
    );
    const { rerender } = render(actions(move({ state: 'waiting' })));

    press('Cancel');

    expect(await screen.findByRole('alert')).toHaveTextContent(refusal);
    expect(onRefused).toHaveBeenCalledOnce();
    expect(onOperation).not.toHaveBeenCalled();
    rerender(actions(move({ cancel_acknowledgement: 'source_ended_copy_kept' })));
    expect(screen.getByRole('alert')).toHaveTextContent(refusal);
    press('Cancel');
    expect(question()).toBeInTheDocument();
  });

  it('sends the reason its question gave, though the move has stopped for another since', async () => {
    vi.mocked(api.cancelMoveAndDeleteCopy).mockRejectedValue(new Error('Refused'));
    const { rerender } = render(
      actions(move({ cancel_acknowledgement: 'source_silent_copy_kept' })),
    );
    press('Cancel');
    rerender(actions(move({ cancel_acknowledgement: 'source_ended_copy_kept' })));
    expect(question()).toHaveTextContent('did not answer');

    press('Cancel move and delete copy');

    await waitFor(() => expect(onRefused).toHaveBeenCalledOnce());
    expect(api.cancelMoveAndDeleteCopy).toHaveBeenCalledExactlyOnceWith(
      'move-a',
      'source_silent_copy_kept',
    );
  });

  it('says that the old server is asked while a move is being cancelled', async () => {
    let answer = (_: { operation: ComputeOperation }) => {};
    vi.mocked(api.actOnComputeOperation).mockReturnValue(
      new Promise((resolve) => {
        answer = resolve;
      }),
    );
    render(actions(move({ state: 'waiting' })));

    press('Cancel');

    const asking = screen.getByRole('button', { name: 'Checking the old server…' });
    expect(asking).toHaveAttribute('aria-disabled', 'true');
    answer({ operation: move({ state: 'cancelled' }) });
    expect(await screen.findByRole('button', { name: 'Cancel' })).toBeInTheDocument();
  });

  it('retries without a question', async () => {
    const retried = move({ state: 'pending' });
    vi.mocked(api.actOnComputeOperation).mockResolvedValue({ operation: retried });
    render(actions(move({ cancel_acknowledgement: 'source_silent_copy_kept' })));

    press('Try again');

    await waitFor(() => expect(onOperation).toHaveBeenCalledWith(retried));
    expect(api.actOnComputeOperation).toHaveBeenCalledWith('move-a', 'retry');
  });

  it('offers nothing that the operation does not allow', () => {
    render(actions(move({ allowed_actions: ['resolve'] })));
    expect(screen.queryByRole('button')).toBeNull();
  });
});
