// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';
import { cleanup, fireEvent, render, screen } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { pressOutsideDialog } from '@/test/dialogs';
import { ConfirmDialog, type ConfirmDialogProps } from './ConfirmDialog';

afterEach(cleanup);

function ask(props: Partial<ConfirmDialogProps> = {}) {
  const onCancel = vi.fn();
  const onConfirm = vi.fn();
  render(
    <ConfirmDialog
      title="Delete server"
      confirmLabel="Delete"
      cancelLabel="Cancel"
      onCancel={onCancel}
      onConfirm={onConfirm}
      {...props}
    >
      Its files are lost.
    </ConfirmDialog>,
  );
  return { onCancel, onConfirm };
}

describe('the confirmation', () => {
  it('says its question and starts on Cancel', () => {
    ask({ danger: true });
    const dialog = screen.getByRole('dialog', { name: 'Delete server' });
    expect(dialog).toHaveAccessibleDescription('Its files are lost.');
    expect(screen.getByRole('button', { name: 'Cancel' })).toHaveFocus();
    expect(screen.getByRole('button', { name: 'Delete' })).toHaveClass('ui-button-danger');
  });

  it('can start on a yes that takes nothing away', () => {
    ask({ initialFocus: 'confirm' });
    expect(screen.getByRole('button', { name: 'Delete' })).toHaveFocus();
  });

  it.each([
    ['Cancel', () => fireEvent.click(screen.getByRole('button', { name: 'Cancel' }))],
    ['Escape', () => fireEvent.keyDown(window, { key: 'Escape' })],
    ['a press outside', () => pressOutsideDialog()],
  ])('takes %s for a no', (_name, answer) => {
    const { onCancel, onConfirm } = ask();
    answer();
    expect(onCancel).toHaveBeenCalledOnce();
    expect(onConfirm).not.toHaveBeenCalled();
  });

  it('holds every answer while a yes is on its way', () => {
    const { onCancel, onConfirm } = ask({ busy: true });
    fireEvent.click(screen.getByRole('button', { name: 'Delete' }));
    fireEvent.click(screen.getByRole('button', { name: 'Cancel' }));
    fireEvent.keyDown(window, { key: 'Escape' });
    pressOutsideDialog();
    expect(onCancel).not.toHaveBeenCalled();
    expect(onConfirm).not.toHaveBeenCalled();
  });

  it('says why the last yes failed, and offers no yes when there is none', () => {
    ask({ error: 'The server refused.', confirmLabel: undefined });
    expect(screen.getByRole('alert')).toHaveTextContent('The server refused.');
    expect(screen.getAllByRole('button')).toHaveLength(1);
  });
});
