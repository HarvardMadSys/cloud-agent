// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';
import { act, cleanup, fireEvent, render, screen } from '@testing-library/react';
import { useState } from 'react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { ConfirmInline } from './ConfirmInline';

afterEach(cleanup);

const onConfirm = vi.fn();
const onCancel = vi.fn();

function Row(props: { busy?: boolean; held?: boolean; danger?: boolean }) {
  const [asking, setAsking] = useState(false);
  return (
    <>
      <button onClick={() => setAsking(true)}>Remove</button>
      {asking ? (
        <ConfirmInline
          title="Remove laptop?"
          confirmLabel="Remove it"
          cancelLabel="Keep it"
          onConfirm={onConfirm}
          onCancel={() => {
            onCancel();
            setAsking(false);
          }}
          {...props}
        >
          Its key stops working.
        </ConfirmInline>
      ) : null}
    </>
  );
}

function open(props: Parameters<typeof Row>[0] = {}) {
  onConfirm.mockClear();
  onCancel.mockClear();
  render(<Row {...props} />);
  const opener = screen.getByRole('button', { name: 'Remove' });
  opener.focus();
  fireEvent.click(opener);
  return opener;
}

describe('a question asked in place', () => {
  it('is named by the question, described by what follows, and starts on the way back', () => {
    open();
    const question = screen.getByRole('alertdialog', { name: 'Remove laptop?' });
    expect(question).toHaveAccessibleDescription('Its key stops working.');
    expect(screen.getByRole('button', { name: 'Keep it' })).toHaveFocus();
    expect(screen.getByRole('button', { name: 'Remove it' })).toHaveClass('ui-button-danger');
    fireEvent.click(screen.getByRole('button', { name: 'Remove it' }));
    expect(onConfirm).toHaveBeenCalledOnce();
    expect(onCancel).not.toHaveBeenCalled();
  });

  it.each([{ isComposing: true }, { keyCode: 229 }])(
    'leaves an Escape that drops an input method’s word alone (%o)',
    (composing) => {
      open();
      fireEvent.keyDown(screen.getByRole('alertdialog'), { key: 'Escape', ...composing });
      expect(onCancel).not.toHaveBeenCalled();
    },
  );

  it.each([
    ['its button', () => fireEvent.click(screen.getByRole('button', { name: 'Keep it' }))],
    ['Escape', () => fireEvent.keyDown(document.activeElement!, { key: 'Escape' })],
  ])('goes back with %s, and focus with it', async (_name, back) => {
    const opener = open();
    await act(async () => void back());
    expect(onCancel).toHaveBeenCalledOnce();
    expect(onConfirm).not.toHaveBeenCalled();
    expect(screen.queryByRole('alertdialog')).toBeNull();
    expect(opener).toHaveFocus();
  });

  it('holds both answers while a yes is on its way, without losing focus', () => {
    open({ busy: true });
    const yes = screen.getByRole('button', { name: 'Remove it' });
    yes.focus();
    fireEvent.click(yes);
    fireEvent.click(screen.getByRole('button', { name: 'Keep it' }));
    fireEvent.keyDown(yes, { key: 'Escape' });
    expect(yes).toHaveAttribute('aria-disabled', 'true');
    // Busy, not only held: it keeps its colour.
    expect(yes).toHaveAttribute('aria-busy', 'true');
    expect(yes).toHaveFocus();
    expect(onConfirm).not.toHaveBeenCalled();
    expect(onCancel).not.toHaveBeenCalled();
  });

  it('can hold only the yes', () => {
    open({ held: true, danger: false });
    const yes = screen.getByRole('button', { name: 'Remove it' });
    expect(yes).toHaveClass('ui-button-primary');
    fireEvent.click(yes);
    expect(onConfirm).not.toHaveBeenCalled();
    fireEvent.click(screen.getByRole('button', { name: 'Keep it' }));
    expect(onCancel).toHaveBeenCalledOnce();
  });

  it('comes into view whole when it opens below the view', () => {
    const scrolled = vi.fn();
    Element.prototype.scrollIntoView = function (options) {
      scrolled(this.getAttribute('role'), options);
    };
    try {
      render(
        <ConfirmInline
          title="Delete lab?"
          confirmLabel="Delete"
          cancelLabel="Cancel"
          onConfirm={vi.fn()}
          onCancel={vi.fn()}
        />,
      );
      expect(scrolled.mock.calls).toEqual([['alertdialog', { block: 'nearest' }]]);
    } finally {
      delete (Element.prototype as Partial<Element>).scrollIntoView;
    }
  });
});
