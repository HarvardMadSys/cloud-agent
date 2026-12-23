// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';
import { cleanup, fireEvent, render, screen } from '@testing-library/react';
import { useRef, useState } from 'react';
import { afterEach, expect, it, vi } from 'vitest';
import { usePopupMenu } from '@/components/ui/usePopupMenu';
import { ComposerOptionsButton, ComposerOptionsPanel, useComposerOptions } from './ComposerOptions';
import { escapeStopsRunMark } from './escapeStopsRun';

afterEach(cleanup);

function Options({ initiallyActive = false }: { initiallyActive?: boolean }) {
  const [active, setActive] = useState(initiallyActive);
  const options = useComposerOptions(active);
  return (
    <>
      <ComposerOptionsButton options={options} />
      <ComposerOptionsPanel options={options}>
        <button type="button" onClick={() => setActive(!active)}>
          Improve prompt
        </button>
      </ComposerOptionsPanel>
    </>
  );
}

it('keeps secondary controls mounted but hidden until the options are opened', () => {
  render(<Options />);
  const trigger = screen.getByRole('button', { name: 'Prompt options' });
  expect(trigger).toHaveAttribute('aria-haspopup', 'dialog');
  expect(trigger).toHaveAttribute('aria-expanded', 'false');
  expect(screen.queryByRole('dialog', { name: 'Prompt options' })).not.toBeInTheDocument();
  expect(screen.getByText('Improve prompt')).not.toBeVisible();

  fireEvent.click(trigger);
  expect(trigger).toHaveAttribute('aria-expanded', 'true');
  const panel = screen.getByRole('dialog', { name: 'Prompt options' });
  expect(trigger).toHaveAttribute('aria-controls', panel.id);
  const rewrite = screen.getByRole('button', { name: 'Improve prompt' });
  rewrite.focus();

  fireEvent.keyDown(rewrite, { key: 'Escape' });
  expect(trigger).toHaveAttribute('aria-expanded', 'false');
  expect(trigger).toHaveFocus();
});

it('closes on Escape from its own button, where focus stays after opening', () => {
  render(<Options />);
  const trigger = screen.getByRole('button', { name: 'Prompt options' });
  fireEvent.click(trigger);
  trigger.focus();

  // `dispatchEvent` answers false once a handler claimed the key; unclaimed, this press would stop
  // the run.
  expect(fireEvent.keyDown(trigger, { key: 'Escape' })).toBe(false);
  expect(trigger).toHaveAttribute('aria-expanded', 'false');
  expect(trigger).toHaveFocus();

  expect(fireEvent.keyDown(trigger, { key: 'Escape' })).toBe(true);
});

it('closes on Escape after a press on its padding, which leaves focus in it', () => {
  render(<Options />);
  const trigger = screen.getByRole('button', { name: 'Prompt options' });
  fireEvent.click(trigger);
  const panel = screen.getByRole('dialog', { name: 'Prompt options' });
  panel.focus();
  expect(panel).toHaveFocus();
  // Unclaimed, this press would stop the run.
  expect(fireEvent.keyDown(panel, { key: 'Escape' })).toBe(false);
  expect(trigger).toHaveAttribute('aria-expanded', 'false');
  expect(trigger).toHaveFocus();
});

it('leaves an Escape pressed elsewhere to what has focus', () => {
  const pressed = vi.fn();
  render(
    <>
      <Options />
      <input aria-label="Title" onKeyDown={(event) => pressed(event.defaultPrevented)} />
    </>,
  );
  const trigger = screen.getByRole('button', { name: 'Prompt options' });
  fireEvent.click(trigger);
  const title = screen.getByRole('textbox', { name: 'Title' });
  title.focus();
  expect(fireEvent.keyDown(title, { key: 'Escape' })).toBe(true);
  expect(pressed).toHaveBeenCalledExactlyOnceWith(false);
  expect(trigger).toHaveAttribute('aria-expanded', 'true');
  expect(title).toHaveFocus();
});

/** A message box where an Escape the panel leaves would stop the run. */
function MessageBox() {
  return <textarea aria-label="Message" {...escapeStopsRunMark(0)} />;
}

it('takes an Escape that would stop the run, from the page and from the empty message box', () => {
  render(
    <>
      <Options />
      <MessageBox />
      <button type="button">Queue</button>
    </>,
  );
  const trigger = screen.getByRole('button', { name: 'Prompt options' });
  const message = screen.getByRole('textbox', { name: 'Message' });
  for (const from of [document.body, screen.getByRole('button', { name: 'Queue' }), message]) {
    fireEvent.click(trigger);
    expect(trigger).toHaveAttribute('aria-expanded', 'true');
    from.focus();
    expect(fireEvent.keyDown(from, { key: 'Escape' })).toBe(false);
    expect(trigger).toHaveAttribute('aria-expanded', 'false');
    expect(from === message ? message : trigger).toHaveFocus();
    expect(fireEvent.keyDown(from, { key: 'Escape' })).toBe(true);
  }

  fireEvent.click(trigger);
  fireEvent.change(message, { target: { value: 'and also' } });
  expect(fireEvent.keyDown(message, { key: 'Escape' })).toBe(true);
  expect(trigger).toHaveAttribute('aria-expanded', 'true');
});

it('takes no Escape from the page while its work is active or its composer is out of view', () => {
  const composer = (hidden: boolean) => (
    <div hidden={hidden}>
      <Options />
    </div>
  );
  const { rerender } = render(composer(false));
  const trigger = screen.getByRole('button', { name: 'Prompt options' });
  fireEvent.click(trigger);
  const work = screen.getByRole('button', { name: 'Improve prompt' });
  fireEvent.click(work);
  expect(fireEvent.keyDown(document.body, { key: 'Escape' })).toBe(true);
  // One pressed in it is taken all the same, and closes nothing.
  expect(fireEvent.keyDown(work, { key: 'Escape' })).toBe(false);
  fireEvent.click(work);
  expect(trigger).toHaveAttribute('aria-expanded', 'true');

  rerender(composer(true));
  expect(fireEvent.keyDown(document.body, { key: 'Escape' })).toBe(true);
  expect(trigger).toHaveAttribute('aria-expanded', 'true');
});

function Menu() {
  const [open, setOpen] = useState(false);
  const triggerRef = useRef<HTMLButtonElement>(null);
  const menuRef = useRef<HTMLDivElement>(null);
  const popup = usePopupMenu({ open, onOpenChange: setOpen, triggerRef, menuRef });
  return (
    <>
      <button ref={triggerRef} type="button" onClick={() => setOpen(true)}>
        Model
      </button>
      {open ? (
        <div ref={menuRef} role="menu" style={popup.style} onKeyDown={popup.onKeyDown}>
          <button type="button" role="menuitem">
            Opus
          </button>
        </div>
      ) : null}
    </>
  );
}

it('leaves Escape to a menu opened while its work was active, once that ends', () => {
  render(
    <>
      <Options />
      <Menu />
    </>,
  );
  const trigger = screen.getByRole('button', { name: 'Prompt options' });
  fireEvent.click(trigger);
  const work = screen.getByRole('button', { name: 'Improve prompt' });
  fireEvent.click(work);
  fireEvent.click(screen.getByRole('button', { name: 'Model' }));
  expect(screen.getByRole('menu')).toBeVisible();
  fireEvent.click(work);
  expect(trigger).toBeEnabled();
  expect(trigger).toHaveAttribute('aria-expanded', 'true');

  fireEvent.keyDown(document.activeElement!, { key: 'Escape' });
  expect(screen.queryByRole('menu')).not.toBeInTheDocument();
  expect(trigger).toHaveAttribute('aria-expanded', 'true');
});

it('stays open while its work is active, and closes again only once it ends', () => {
  render(<Options initiallyActive />);
  const trigger = screen.getByRole('button', { name: 'Prompt options' });
  expect(trigger).toHaveAttribute('aria-expanded', 'true');
  expect(trigger).toBeDisabled();
  const rewrite = screen.getByRole('button', { name: 'Improve prompt' });
  fireEvent.keyDown(rewrite, { key: 'Escape' });
  expect(screen.getByRole('dialog', { name: 'Prompt options' })).toBeVisible();

  fireEvent.click(rewrite);
  expect(trigger).toBeEnabled();
  expect(trigger).toHaveAttribute('aria-expanded', 'false');
});

it('puts itself away on a press outside, leaving focus there, unless its work is active', () => {
  const { unmount } = render(
    <>
      <Options />
      <button type="button">Elsewhere</button>
    </>,
  );
  const trigger = screen.getByRole('button', { name: 'Prompt options' });
  fireEvent.click(trigger);
  const panel = screen.getByRole('dialog', { name: 'Prompt options' });
  fireEvent.pointerDown(screen.getByRole('button', { name: 'Improve prompt' }));
  expect(panel).toBeVisible();
  const elsewhere = screen.getByRole('button', { name: 'Elsewhere' });
  elsewhere.focus();
  fireEvent.pointerDown(elsewhere);
  expect(trigger).toHaveAttribute('aria-expanded', 'false');
  expect(elsewhere).toHaveFocus();
  unmount();

  render(
    <>
      <Options initiallyActive />
      <button type="button">Elsewhere</button>
    </>,
  );
  fireEvent.pointerDown(screen.getByRole('button', { name: 'Elsewhere' }));
  expect(screen.getByRole('dialog', { name: 'Prompt options' })).toBeVisible();
});
