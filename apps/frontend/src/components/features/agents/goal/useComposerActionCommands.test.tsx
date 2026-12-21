// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';

import { useRef, useState } from 'react';
import { cleanup, fireEvent, render, screen, within } from '@testing-library/react';
import { afterEach, expect, it, vi } from 'vitest';

import { LocaleProvider } from '@/components/providers/LocaleProvider';
import { ComposerCommandMenu } from '../composer/ComposerCommandMenu';
import { useGoalCommand, type ComposerActions } from './useGoalCommand';

// The commands that act on the task (`/stop`, `/retry`, `/fork`, `/model`,
// `/diff`, `/export`): each runs its action and is never sent, a draft that
// goes on after the token is a message, and one that cannot act now says why
// instead.

afterEach(cleanup);

function Composer({
  actions,
  send = vi.fn(),
  onUnavailable = vi.fn(),
}: {
  actions?: ComposerActions;
  send?: (text: string) => void;
  onUnavailable?: (name: string, reason: string) => void;
}) {
  const [value, setValue] = useState('');
  const box = useRef<HTMLTextAreaElement>(null);
  const command = useGoalCommand({
    value,
    setValue,
    focusComposer: () => box.current?.focus(),
    onNeedsObjective: vi.fn(),
    onApply: vi.fn(),
    onError: vi.fn(),
    actions,
    onUnavailable,
  });
  return (
    <form>
      <ComposerCommandMenu
        id={command.menuId}
        entries={command.entries}
        activeIndex={command.activeIndex}
        onHighlight={command.onHighlight}
        onChoose={command.onChoose}
      />
      <textarea
        ref={box}
        aria-label="Message"
        value={value}
        onChange={(event) => setValue(event.target.value)}
        onKeyDown={(event) => {
          if (command.onKeyDown(event)) return;
          if (event.key === 'Enter') {
            event.preventDefault();
            void command.submit().then((consumed) => {
              if (!consumed) send(value);
            });
          }
        }}
      />
    </form>
  );
}

function show(props: Parameters<typeof Composer>[0] = {}) {
  render(
    <LocaleProvider>
      <Composer {...props} />
    </LocaleProvider>,
  );
  const box = screen.getByLabelText('Message');
  box.focus();
  return box;
}

function actions(overrides: ComposerActions = {}): ComposerActions {
  return {
    stop: { run: vi.fn() },
    retry: { run: vi.fn() },
    fork: { run: vi.fn() },
    model: { run: vi.fn() },
    diff: { run: vi.fn() },
    export: { run: vi.fn() },
    ...overrides,
  };
}

it('lists each command with a line that says what it does', () => {
  const box = show({ actions: actions() });
  fireEvent.change(box, { target: { value: '/' } });
  const menu = screen.getByRole('listbox', { name: 'Commands' });
  const rows = within(menu).getAllByRole('option');
  expect(rows.map((row) => row.textContent)).toEqual([
    'GoalSet or view the goal for a long-running task',
    'StopStop the current run',
    'RetrySend your last message again as a new run',
    'ForkStart a new task from this run that shares its workspace',
    'ModelChoose the model for your next message',
    'DiffOpen Changes, the diff of this task’s whole workspace',
    'ExportDownload the task log',
  ]);
});

it('runs the chosen command, sends nothing and clears its token', async () => {
  const send = vi.fn();
  const wired = actions();
  const box = show({ actions: wired, send });
  fireEvent.change(box, { target: { value: '/di' } });
  fireEvent.keyDown(box, { key: 'Enter' });
  expect(wired.diff!.run).toHaveBeenCalledOnce();
  expect(box).toHaveValue('');

  fireEvent.change(box, { target: { value: '/' } });
  fireEvent.click(screen.getByRole('option', { name: /^Export/ }));
  expect(wired.export!.run).toHaveBeenCalledOnce();
  expect(box).toHaveValue('');
  expect(send).not.toHaveBeenCalled();
});

it('runs a command typed alone, and sends a message that only starts with one', async () => {
  const send = vi.fn();
  const wired = actions();
  const box = show({ actions: wired, send });
  // The space closes the menu; Enter still takes the command.
  fireEvent.change(box, { target: { value: '/stop ' } });
  fireEvent.keyDown(box, { key: 'Enter' });
  await vi.waitFor(() => expect(wired.stop!.run).toHaveBeenCalledOnce());
  expect(box).toHaveValue('');
  expect(send).not.toHaveBeenCalled();

  fireEvent.change(box, { target: { value: '/export the table to csv' } });
  fireEvent.keyDown(box, { key: 'Enter' });
  await vi.waitFor(() => expect(send).toHaveBeenCalledWith('/export the table to csv'));
  expect(wired.export!.run).not.toHaveBeenCalled();
});

it('says why a command cannot act now, in its row and when it is chosen', async () => {
  const onUnavailable = vi.fn();
  const wired = actions({ stop: { run: vi.fn(), blocked: 'Nothing is running.' } });
  const box = show({ actions: wired, onUnavailable });
  fireEvent.change(box, { target: { value: '/st' } });
  const row = screen.getByRole('option', { name: /^Stop/ });
  expect(row).toHaveAttribute('aria-disabled', 'true');
  expect(row).toHaveTextContent('Nothing is running.');
  expect(row).not.toHaveTextContent('Stop the current run');

  fireEvent.keyDown(box, { key: 'Enter' });
  expect(onUnavailable).toHaveBeenCalledWith('stop', 'Nothing is running.');
  expect(wired.stop!.run).not.toHaveBeenCalled();
  expect(box).toHaveValue('');

  // Typed whole, it is still the command: never sent as a message.
  fireEvent.change(box, { target: { value: '/stop ' } });
  fireEvent.keyDown(box, { key: 'Enter' });
  await vi.waitFor(() => expect(onUnavailable).toHaveBeenCalledTimes(2));
  expect(wired.stop!.run).not.toHaveBeenCalled();
});

it('offers only the commands it has an action for, and sends the others as text', async () => {
  const send = vi.fn();
  const box = show({ actions: { diff: { run: vi.fn() } }, send });
  fireEvent.change(box, { target: { value: '/' } });
  expect(screen.getAllByRole('option').map((row) => row.id.split('-').at(-1))).toEqual([
    'goal',
    'diff',
  ]);
  fireEvent.change(box, { target: { value: '/stop please' } });
  fireEvent.keyDown(box, { key: 'Enter' });
  await vi.waitFor(() => expect(send).toHaveBeenCalledWith('/stop please'));
});
