// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';

import { cleanup, fireEvent, render, screen, within } from '@testing-library/react';
import { useRef, useState, type ReactNode } from 'react';
import { createPortal } from 'react-dom';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { useModalDialog } from './useModalDialog';
import { useTopLayerEscape } from './useTopLayerEscape';
import { press } from '@/test/heldRequest';

function Modal({
  title,
  busy = false,
  onClose,
  children,
}: {
  title: string;
  busy?: boolean;
  onClose: () => void;
  children?: ReactNode;
}) {
  const panel = useRef<HTMLDivElement>(null);
  useModalDialog(panel, { busy, onClose });
  return createPortal(
    <div data-testid={`${title}-overlay`}>
      <div ref={panel} role="dialog" aria-label={title} aria-modal="true">
        <button disabled={busy} onClick={onClose}>
          Close {title}
        </button>
        {children}
      </div>
    </div>,
    document.body,
  );
}

afterEach(() => {
  cleanup();
  document.body.style.overflow = '';
});

describe('shared modal ownership', () => {
  it('keeps focus on the panel when busy disables every control', () => {
    const close = vi.fn();
    const { rerender } = render(<Modal title="Saving" onClose={close} />);
    expect(screen.getByRole('button', { name: 'Close Saving' })).toHaveFocus();

    rerender(<Modal title="Saving" busy onClose={close} />);
    const dialog = screen.getByRole('dialog', { name: 'Saving' });
    expect(dialog).toHaveFocus();
    fireEvent.keyDown(window, { key: 'Tab' });
    expect(dialog).toHaveFocus();
    fireEvent.keyDown(window, { key: 'Tab', shiftKey: true });
    expect(dialog).toHaveFocus();
    fireEvent.keyDown(window, { key: 'Escape' });
    expect(close).not.toHaveBeenCalled();

    rerender(<Modal title="Saving" onClose={close} />);
    fireEvent.keyDown(window, { key: 'Tab' });
    expect(screen.getByRole('button', { name: 'Close Saving' })).toHaveFocus();
  });

  it.each([{ isComposing: true }, { keyCode: 229 }])(
    'leaves Escape and Tab to an input method choosing a word (%o)',
    (composing) => {
      const close = vi.fn();
      render(
        <Modal title="Name" onClose={close}>
          <input aria-label="Name" />
        </Modal>,
      );
      const field = screen.getByRole('textbox', { name: 'Name' });
      field.focus();
      expect(fireEvent.keyDown(field, { key: 'Escape', ...composing })).toBe(true);
      expect(fireEvent.keyDown(field, { key: 'Tab', ...composing })).toBe(true);
      expect(close).not.toHaveBeenCalled();
      expect(field).toHaveFocus();

      fireEvent.keyDown(field, { key: 'Escape' });
      expect(close).toHaveBeenCalledOnce();
    },
  );

  it('keeps from the page an Escape that drops a word being composed', () => {
    const page = vi.fn();
    render(
      <Modal title="Name" onClose={vi.fn()}>
        <input aria-label="Name" />
      </Modal>,
    );
    window.addEventListener('keydown', page);
    fireEvent.keyDown(screen.getByRole('textbox'), { key: 'Escape', isComposing: true });
    window.removeEventListener('keydown', page);
    expect(page).not.toHaveBeenCalled();
  });

  it('closes a popup before its dialog, also when both open at once', () => {
    const close = vi.fn();
    function Popup() {
      const [open, setOpen] = useState(true);
      const trigger = useRef<HTMLButtonElement>(null);
      useTopLayerEscape(open, () => setOpen(false), trigger);
      return <button ref={trigger}>{open ? 'Open' : 'Closed'}</button>;
    }
    render(
      <Modal title="Name" onClose={close}>
        <Popup />
      </Modal>,
    );
    fireEvent.keyDown(document.activeElement!, { key: 'Escape' });
    expect(screen.getByRole('button', { name: 'Closed' })).toHaveFocus();
    expect(close).not.toHaveBeenCalled();
    fireEvent.keyDown(document.activeElement!, { key: 'Escape' });
    expect(close).toHaveBeenCalledOnce();
  });

  it('leaves an outer dialog open when a popup in the inner one has the Escape', () => {
    const [outer, inner] = [vi.fn(), vi.fn()];
    const dialogs = (nested: boolean) => (
      <Modal title="Outer" onClose={outer}>
        {nested && (
          <Modal title="Inner" onClose={inner}>
            <div data-modal-popup="owner">
              <button>Choice</button>
            </div>
          </Modal>
        )}
      </Modal>
    );
    const { rerender } = render(dialogs(false));
    rerender(dialogs(true));
    fireEvent.keyDown(screen.getByRole('button', { name: 'Choice' }), { key: 'Escape' });
    expect(inner).not.toHaveBeenCalled();
    expect(outer).not.toHaveBeenCalled();
  });

  it('restores nested isolation, focus, and the original inert and overflow values', () => {
    function Nested() {
      const [parent, setParent] = useState(false);
      const [child, setChild] = useState(false);
      return (
        <>
          <button onClick={() => setParent(true)}>Open parent</button>
          {createPortal(
            <div
              data-testid="already-inert"
              ref={(node) => node?.setAttribute('inert', 'original')}
            >
              Unavailable background
            </div>,
            document.body,
          )}
          {parent && (
            <Modal title="Parent" onClose={() => setParent(false)}>
              <button onClick={() => setChild(true)}>Open child</button>
              {child && <Modal title="Child" onClose={() => setChild(false)} />}
            </Modal>
          )}
        </>
      );
    }
    document.body.style.overflow = 'scroll';
    const { container } = render(<Nested />);
    const opener = screen.getByRole('button', { name: 'Open parent' });
    press(opener);
    expect(container).toHaveAttribute('inert');
    expect(document.body.style.overflow).toBe('hidden');

    const parent = screen.getByRole('dialog', { name: 'Parent' });
    const childOpener = within(parent).getByRole('button', { name: 'Open child' });
    press(childOpener);
    expect(screen.getByTestId('Parent-overlay')).toHaveAttribute('inert');
    expect(screen.getByRole('button', { name: 'Close Child' })).toHaveFocus();
    opener.focus();
    expect(screen.getByRole('button', { name: 'Close Child' })).toHaveFocus();

    fireEvent.keyDown(window, { key: 'Escape' });
    expect(screen.queryByRole('dialog', { name: 'Child' })).not.toBeInTheDocument();
    expect(screen.getByTestId('Parent-overlay')).not.toHaveAttribute('inert');
    expect(container).toHaveAttribute('inert');
    expect(childOpener).toHaveFocus();
    expect(document.body.style.overflow).toBe('hidden');

    fireEvent.keyDown(window, { key: 'Escape' });
    expect(container).not.toHaveAttribute('inert');
    expect(screen.getByTestId('already-inert')).toHaveAttribute('inert', 'original');
    expect(opener).toHaveFocus();
    expect(document.body.style.overflow).toBe('scroll');
  });

  it('skips CSS-hidden descendants and follows native radio tab groups', () => {
    render(
      <Modal title="Choices" onClose={vi.fn()}>
        <div style={{ display: 'none' }}>
          <button>Hidden action</button>
        </div>
        <input type="radio" name="choice" aria-label="First" />
        <input type="radio" name="choice" aria-label="Selected" defaultChecked />
        <button>Last action</button>
      </Modal>,
    );
    fireEvent.keyDown(window, { key: 'Tab' });
    expect(screen.getByRole('radio', { name: 'Selected' })).toHaveFocus();
    fireEvent.keyDown(window, { key: 'Tab' });
    expect(screen.getByRole('button', { name: 'Last action' })).toHaveFocus();
    fireEvent.keyDown(window, { key: 'Tab' });
    expect(screen.getByRole('button', { name: 'Close Choices' })).toHaveFocus();
  });

  it('reaches a disclosure summary, and what it discloses only while it is open', () => {
    render(
      <Modal title="History" onClose={vi.fn()}>
        <details>
          <summary>Revision 2</summary>
          <button>Restore</button>
        </details>
        <button>Done</button>
      </Modal>,
    );
    const summary = screen.getByText('Revision 2');
    fireEvent.keyDown(window, { key: 'Tab' });
    expect(summary).toHaveFocus();
    fireEvent.keyDown(window, { key: 'Tab' });
    expect(screen.getByRole('button', { name: 'Done' })).toHaveFocus();

    summary.closest('details')!.open = true;
    fireEvent.keyDown(window, { key: 'Tab', shiftKey: true });
    expect(screen.getByRole('button', { name: 'Restore' })).toHaveFocus();
  });

  it('moves past a control that does not take focus instead of holding Tab on it', () => {
    render(
      <Modal title="Refusing" onClose={vi.fn()}>
        <button>Unfocusable</button>
        <button>Next action</button>
      </Modal>,
    );
    // A browser can refuse focus for reasons the DOM does not show.
    screen.getByRole('button', { name: 'Unfocusable' }).focus = vi.fn();

    fireEvent.keyDown(window, { key: 'Tab' });
    expect(screen.getByRole('button', { name: 'Next action' })).toHaveFocus();
    fireEvent.keyDown(window, { key: 'Tab', shiftKey: true });
    expect(screen.getByRole('button', { name: 'Close Refusing' })).toHaveFocus();
  });
});
