// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';

import type { ComponentProps } from 'react';
import { cleanup, fireEvent, render, screen } from '@testing-library/react';
import { afterEach, expect, it, vi } from 'vitest';

import { onPlatform } from '@/lib/platformTestSupport';
import { ComposerMessageActions } from './ConversationComposer';

afterEach(cleanup);

function actions(props: Partial<ComponentProps<typeof ComposerMessageActions>> = {}) {
  return (
    <ComposerMessageActions
      label="Queue message"
      title="Send after this turn"
      busy={false}
      disabled={false}
      steerLabel="Steer now"
      steerTitle="Send into this turn — Ctrl+Enter"
      labelled={false}
      {...props}
    />
  );
}

it('exposes separate queue and steer actions without submitting the form when steering', () => {
  const submit = vi.fn((event) => event.preventDefault());
  const steer = vi.fn();
  render(<form onSubmit={submit}>{actions({ onSteer: steer })}</form>);
  fireEvent.click(screen.getByRole('button', { name: 'Steer now' }));
  expect(steer).toHaveBeenCalledOnce();
  expect(submit).not.toHaveBeenCalled();
  expect(screen.getByRole('button', { name: 'Steer now' })).toHaveAttribute(
    'aria-keyshortcuts',
    'Control+Enter',
  );
  fireEvent.click(screen.getByRole('button', { name: 'Queue message' }));
  expect(submit).toHaveBeenCalledOnce();
});

it('names Command+Enter as the steer chord on a Mac', () => {
  onPlatform('MacIntel');
  render(actions({ onSteer: () => {} }));
  expect(screen.getByRole('button', { name: 'Steer now' })).toHaveAttribute(
    'aria-keyshortcuts',
    'Meta+Enter',
  );
});

it.each([
  { busy: true, disabled: false },
  { busy: false, disabled: true },
])('prevents both actions while unavailable: %s', ({ busy, disabled }) => {
  const submit = vi.fn((event) => event.preventDefault());
  const steer = vi.fn();
  render(<form onSubmit={submit}>{actions({ busy, disabled, onSteer: steer })}</form>);
  for (const button of screen.getAllByRole('button')) {
    expect(button).toBeDisabled();
    fireEvent.click(button);
  }
  expect(submit).not.toHaveBeenCalled();
  expect(steer).not.toHaveBeenCalled();
});

it('shows the supplied localized send label and omits steering when it is unsupported', () => {
  render(actions({ label: '发送', title: '发送消息', steerLabel: '立即引导' }));
  expect(screen.getByRole('button', { name: '发送' })).toHaveAccessibleDescription('发送消息');
  expect(screen.queryByRole('button', { name: '立即引导' })).not.toBeInTheDocument();
});

it('names both sends and their keys during a run, so the choice shows before sending', () => {
  render(
    actions({
      label: 'Queue',
      title: 'Send after the current run finishes',
      onSteer: () => {},
      labelled: true,
    }),
  );
  const queue = screen.getByRole('button', { name: 'Queue' });
  expect(queue).toHaveTextContent('Queue⏎');
  expect(screen.getByRole('button', { name: 'Steer now' })).toHaveTextContent(/Steer now(Ctrl )?⏎/);
  // The keys give way in a narrow composer and on a touch screen, which has no Enter key.
  for (const hint of screen.getAllByText(/⏎/)) {
    expect(hint).toHaveAttribute('data-composer-optional');
    expect(hint).toHaveClass('[@media(pointer:coarse)]:hidden');
  }
});

it('stays a round arrow between runs', () => {
  render(actions({ label: 'Send', title: 'Send' }));
  expect(screen.getByRole('button', { name: 'Send' })).toHaveTextContent('');
});
