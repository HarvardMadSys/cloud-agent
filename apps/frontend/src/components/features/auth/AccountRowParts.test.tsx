// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';
import { act, cleanup, fireEvent, render, screen } from '@testing-library/react';
import { useState, type FormEvent } from 'react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { FormActions, escapeCancels, useAction } from './AccountRowParts';

/** A form built as the Account page's are: its request, its buttons, and Esc. */
function Form({ send, ready = true }: { send: () => Promise<void>; ready?: boolean }) {
  const { error, busy, run } = useAction();
  const [open, setOpen] = useState(true);
  if (!open) return <p>Closed</p>;
  function submit(event: FormEvent) {
    event.preventDefault();
    void run(send);
  }
  return (
    <form onSubmit={submit} onKeyDown={escapeCancels(busy, () => setOpen(false))}>
      {error && <p role="alert">{error}</p>}
      <input aria-label="Current password" />
      <FormActions submit="Save" busy={busy} disabled={!ready} onCancel={() => setOpen(false)} />
    </form>
  );
}

/** A request the server refuses only when the test says so. */
function held() {
  let refuse!: (cause: Error) => void;
  const promise = new Promise<void>((_resolve, reject) => {
    refuse = reject;
  });
  return { promise, refuse: (cause: Error) => act(async () => refuse(cause)) };
}

afterEach(cleanup);

describe('an Account form while its request is out', () => {
  it('keeps focus on its submit button through a refusal, and sends the request once', async () => {
    const request = held();
    const send = vi.fn(() => request.promise);
    render(<Form send={send} />);
    const save = screen.getByRole('button', { name: 'Save' });
    save.focus();
    fireEvent.click(save);
    expect(save).toHaveAttribute('aria-disabled', 'true');
    expect(save).toBeEnabled();
    expect(save).toHaveFocus();
    // A second press, and Enter in a field, send nothing more.
    fireEvent.click(save);
    fireEvent.submit(screen.getByLabelText('Current password'));
    expect(send).toHaveBeenCalledTimes(1);

    await request.refuse(new Error('Current password is incorrect.'));
    expect(await screen.findByRole('alert')).toHaveTextContent('Current password is incorrect.');
    expect(save).toHaveAttribute('aria-disabled', 'false');
    expect(save).toHaveFocus();
    fireEvent.click(save);
    expect(send).toHaveBeenCalledTimes(2);
  });

  it('keeps the form, and focus on Cancel, until the request is answered', async () => {
    const request = held();
    render(<Form send={() => request.promise} />);
    fireEvent.click(screen.getByRole('button', { name: 'Save' }));
    const cancel = screen.getByRole('button', { name: 'Cancel' });
    cancel.focus();
    fireEvent.click(cancel);
    fireEvent.keyDown(cancel, { key: 'Escape' });
    expect(cancel).toHaveAttribute('aria-disabled', 'true');
    expect(cancel).toHaveFocus();
    expect(screen.queryByText('Closed')).toBeNull();

    await request.refuse(new Error('Refused.'));
    expect(await screen.findByRole('alert')).toHaveTextContent('Refused.');
    fireEvent.click(cancel);
    expect(screen.getByText('Closed')).toBeInTheDocument();
  });

  it('still disables its submit button while the form is not ready to send', () => {
    render(<Form send={vi.fn()} ready={false} />);
    expect(screen.getByRole('button', { name: 'Save' })).toBeDisabled();
    expect(screen.getByRole('button', { name: 'Cancel' })).toBeEnabled();
  });
});
