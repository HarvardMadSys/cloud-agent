// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';
import { cleanup, fireEvent, render, screen } from '@testing-library/react';
import { useState } from 'react';
import { afterEach, expect, it } from 'vitest';
import { ComposerOptionsButton, ComposerOptionsPanel, useComposerOptions } from './ComposerOptions';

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

// A popover on its button: a non-modal dialog, so it no longer pushes the
// composer and the page down by its height when it opens.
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

  // dispatchEvent answers false once a handler has claimed the key. The task
  // page's Stop shortcut leaves a claimed Escape alone; unclaimed, this press
  // cancelled the running turn.
  expect(fireEvent.keyDown(trigger, { key: 'Escape' })).toBe(false);
  expect(trigger).toHaveAttribute('aria-expanded', 'false');
  expect(trigger).toHaveFocus();

  // Closed, the button has nothing to put away and leaves the key alone.
  expect(fireEvent.keyDown(trigger, { key: 'Escape' })).toBe(true);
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
  // A press inside keeps it.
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
