// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';
import { act, cleanup, fireEvent, render, screen } from '@testing-library/react';
import { useState, type ReactNode } from 'react';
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
    expect(yes).toHaveFocus();
    expect(onConfirm).not.toHaveBeenCalled();
    expect(onCancel).not.toHaveBeenCalled();
  });

  describe('on a page with one flag for all its requests', () => {
    const question = (title: ReactNode, busy: boolean, confirm = () => {}) => (
      <ConfirmInline
        title={title}
        confirmLabel="Remove it"
        cancelLabel="Keep it"
        busy={busy}
        onConfirm={confirm}
        onCancel={vi.fn()}
      />
    );
    function Page({ sends = true }: { sends?: boolean }) {
      const [busy, setBusy] = useState(false);
      const [name, setName] = useState('laptop');
      return (
        <>
          <button onClick={() => setBusy(true)}>Send a test</button>
          <button onClick={() => setBusy(false)}>Answer</button>
          <button onClick={() => setName('server')}>Ask of the server</button>
          <button onClick={() => setName('laptop')}>Ask of the laptop</button>
          {question(`Remove ${name}?`, busy, () => setBusy(sends))}
        </>
      );
    }
    const click = (name: string) => fireEvent.click(screen.getByRole('button', { name }));
    const expectYes = (state: 'ready' | 'busy' | 'held') => {
      const yes = screen.getByRole('button', { name: 'Remove it' });
      expect(yes).toHaveAttribute('aria-disabled', String(state !== 'ready'));
      expect(yes).toHaveAttribute('aria-busy', String(state === 'busy'));
    };

    it('is busy with its own request, and only waits for another', () => {
      render(<Page />);
      click('Send a test');
      expectYes('held');
      click('Answer');
      expectYes('ready');
      click('Remove it');
      expectYes('busy');
      click('Answer');
      expectYes('ready');
      click('Send a test');
      expectYes('held');
    });

    it('does not take the next request for its own after a yes that sent none', () => {
      render(<Page sends={false} />);
      click('Remove it');
      expectYes('ready');
      click('Send a test');
      expectYes('held');
    });

    it('only waits while the request of the question before it is out', () => {
      render(<Page />);
      click('Remove it');
      click('Ask of the server');
      expectYes('held');
      click('Ask of the laptop');
      expectYes('busy');
    });

    it('only waits when it opens again while its request is out', () => {
      const { rerender } = render(question('Remove laptop?', false));
      click('Remove it');
      rerender(<p>Closed</p>);
      rerender(question('Remove laptop?', true));
      expectYes('held');
    });

    it('is busy with a question that is not plain text', () => {
      const title = () => (
        <>
          Remove <strong>laptop</strong>?
        </>
      );
      const { rerender } = render(
        question(title(), false, () => rerender(question(title(), true))),
      );
      click('Remove it');
      expectYes('busy');
    });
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
