// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';

import { act, cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';

import type { KeptModelOffer, ModelConnection } from '@/lib/api/modelConnections';
import { APIError } from '@/lib/utils/errors';

import { OfferedModels } from './OfferedModels';

afterEach(cleanup);

function offer(overrides: Partial<KeptModelOffer> = {}): KeptModelOffer {
  return {
    connection_id: 'mconn_1',
    connection_name: 'Example Inference',
    models: ['kept-b', 'kept-c'],
    room: 14,
    ...overrides,
  };
}

const saved = { id: 'mconn_1' } as ModelConnection;

function deferred<T>() {
  let resolve!: (value: T) => void;
  let reject!: (cause: unknown) => void;
  const promise = new Promise<T>((yes, no) => {
    resolve = yes;
    reject = no;
  });
  return { promise, resolve, reject };
}

describe('OfferedModels', () => {
  it('offers each model with a button that adds it', () => {
    render(<OfferedModels offer={offer()} add={vi.fn()} />);
    const group = screen.getByRole('group', { name: 'Also available on Example Inference' });
    expect(group).toHaveTextContent('Your provider keeps these models for this service.');
    expect(screen.getByRole('button', { name: 'Add kept-b' })).toBeEnabled();
    expect(screen.getByRole('button', { name: 'Add kept-c' })).toBeEnabled();
  });

  it('adds one model at a time, says it is being checked, and stops offering it', async () => {
    const pending = deferred<ModelConnection | undefined>();
    const add = vi.fn(() => pending.promise);
    const onAdded = vi.fn();
    render(<OfferedModels offer={offer()} add={add} onAdded={onAdded} />);

    fireEvent.click(screen.getByRole('button', { name: 'Add kept-b' }));

    expect(add).toHaveBeenCalledWith('kept-b');
    expect(screen.getByRole('status')).toHaveTextContent('Checking kept-b with your key.');
    // Waiting, not disabled: a disabled button would lose focus.
    const busy = screen.getByRole('button', { name: 'Adding kept-b…' });
    expect(busy).toHaveAttribute('aria-disabled', 'true');
    fireEvent.click(busy);
    // Another click waits for this one.
    const other = screen.getByRole('button', { name: 'Add kept-c' });
    expect(other).toHaveAttribute('aria-disabled', 'true');
    fireEvent.click(other);
    expect(add).toHaveBeenCalledTimes(1);

    await act(async () => pending.resolve(saved));

    expect(onAdded).toHaveBeenCalledWith(saved, 'kept-b');
    expect(screen.queryByRole('button', { name: /kept-b/ })).not.toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Add kept-c' })).toBeEnabled();
  });

  it('draws nothing once every model has been added', async () => {
    const add = vi.fn(async () => saved);
    const { container } = render(<OfferedModels offer={offer({ models: ['kept-b'] })} add={add} />);
    fireEvent.click(screen.getByRole('button', { name: 'Add kept-b' }));
    await waitFor(() => expect(container).toBeEmptyDOMElement());
  });

  it.each([
    [
      new APIError('model_connection_verification_failed', 'refused', 422),
      'kept-b could not be verified for any agent, so it was not added.',
    ],
    [
      new APIError('model_connection_check_limit', 'limited', 429),
      'Too many verifications in the last hour. Nothing was added; try again later.',
    ],
    [
      new APIError('model_connection_verification_timeout', 'slow', 504),
      'Verification took too long. Nothing was saved; try again later.',
    ],
    [
      new APIError('model_connection_full', 'full', 422),
      'This connection lists as many models as it can. Remove one to add another.',
    ],
    [
      new APIError('model_connection_model_taken', 'taken', 409, {
        taken: { model: 'kept-b', connection: 'Elsewhere' },
      }),
      'kept-b is already on your connection Elsewhere.',
    ],
    [new Error('offline'), 'Could not add kept-b. Nothing was changed; try again later.'],
  ])('says why a refused model was not added (%s)', async (cause, message) => {
    const add = vi.fn(async () => {
      throw cause;
    });
    render(<OfferedModels offer={offer()} add={add} />);

    fireEvent.click(screen.getByRole('button', { name: 'Add kept-b' }));

    expect(await screen.findByRole('alert')).toHaveTextContent(message);
    // Still offered: nothing was added.
    expect(screen.getByRole('button', { name: 'Add kept-b' })).toBeEnabled();
  });

  it('cannot add to a connection that lists all it can', () => {
    render(<OfferedModels offer={offer({ room: 0 })} add={vi.fn()} />);
    expect(screen.getByRole('group')).toHaveTextContent(
      'This connection lists as many models as it can.',
    );
    expect(screen.getByRole('button', { name: 'Add kept-b' })).toBeDisabled();
  });

  it('is filled once a connection has room for no more', async () => {
    const add = vi.fn(async () => saved);
    render(<OfferedModels offer={offer({ room: 1 })} add={add} />);
    fireEvent.click(screen.getByRole('button', { name: 'Add kept-b' }));
    await waitFor(() => expect(screen.getByRole('button', { name: 'Add kept-c' })).toBeDisabled());
  });

  it('counts an addition once the offer is read again after it', async () => {
    const add = vi.fn(async () => saved);
    const { rerender } = render(
      <OfferedModels offer={offer({ models: ['kept-b', 'kept-c'], room: 2 })} add={add} />,
    );
    fireEvent.click(screen.getByRole('button', { name: 'Add kept-b' }));
    await waitFor(() =>
      expect(screen.queryByRole('button', { name: /kept-b/ })).not.toBeInTheDocument(),
    );

    // Read again: kept-b is listed now, and the offer's room counts it.
    rerender(<OfferedModels offer={offer({ models: ['kept-c'], room: 1 })} add={add} />);
    expect(screen.getByRole('button', { name: 'Add kept-c' })).toBeEnabled();
    expect(screen.getByRole('group')).toHaveTextContent('Your provider keeps these models');

    // Should it leave the connection, a later offer has it again.
    rerender(<OfferedModels offer={offer({ models: ['kept-b', 'kept-c'], room: 2 })} add={add} />);
    expect(screen.getByRole('button', { name: 'Add kept-b' })).toBeEnabled();
  });

  it('waits while its card is busy with something else', () => {
    render(<OfferedModels offer={offer()} add={vi.fn()} disabled />);
    expect(screen.getByRole('button', { name: 'Add kept-b' })).toBeDisabled();
  });
});
