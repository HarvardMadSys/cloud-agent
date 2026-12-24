// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';
import { cleanup, fireEvent, render, screen } from '@testing-library/react';
import { useState } from 'react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import type { AccountIdentity } from '@/lib/api/accounts';
import { OwnerForm } from './AccountRowParts';
import { expectReady, held, press } from '@/test/heldRequest';

function fillPassword() {
  fireEvent.change(screen.getByLabelText('Current password'), { target: { value: 'secret' } });
}

function Form({ send, ready = true }: { send: () => Promise<void>; ready?: boolean }) {
  const [open, setOpen] = useState(true);
  if (!open) return <p>Closed</p>;
  return (
    <OwnerForm
      account={{ has_password: true } as AccountIdentity}
      options={null}
      purpose="set_password"
      submit="Save"
      disabled={!ready}
      send={send}
      onCancel={() => setOpen(false)}
    >
      {() => null}
    </OwnerForm>
  );
}

afterEach(cleanup);

describe('an Account form while its request is out', () => {
  it('keeps focus on its submit button through a refusal, and sends the request once', async () => {
    const request = held<void>();
    const send = vi.fn(() => request.promise);
    render(<Form send={send} />);
    fillPassword();
    const save = screen.getByRole('button', { name: 'Save' });
    press(save);
    expect(save).toHaveAttribute('aria-disabled', 'true');
    expect(save).toBeEnabled();
    expect(save).toHaveFocus();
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
    const request = held<void>();
    render(<Form send={() => request.promise} />);
    fillPassword();
    fireEvent.click(screen.getByRole('button', { name: 'Save' }));
    const cancel = screen.getByRole('button', { name: 'Cancel' });
    press(cancel);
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
    expectReady(screen.getByRole('button', { name: 'Cancel' }));
  });
});
