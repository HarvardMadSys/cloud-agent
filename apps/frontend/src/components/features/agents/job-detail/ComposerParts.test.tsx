// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';
import { act, cleanup, fireEvent, render, screen } from '@testing-library/react';
import { useState } from 'react';
import { afterEach, expect, it, vi } from 'vitest';
import type { ActivityOverview } from '../conversation/activityOverview';
import { ComposerOptionsButton, ComposerOptionsPanel, useComposerOptions } from './ComposerOptions';
import { ComposerTodos } from './ComposerTodos';

afterEach(cleanup);

function overview(statuses: Array<string | undefined>): ActivityOverview {
  return {
    subagents: [],
    taskActivity: {
      kind: 'tasks',
      title: 'Tasks',
      tasks: statuses.map((status, index) => ({
        subject: `Task ${index + 1}`,
        ...(status ? { status } : {}),
        blockedBy: [],
        blocks: [],
      })),
    },
  };
}

it('summarizes the recorded task statuses and toggles the tasks window', () => {
  const toggle = vi.fn();
  render(
    <ComposerTodos
      overview={overview(['in_progress', 'pending', 'pending', 'completed'])}
      open={false}
      toggle={toggle}
    />,
  );
  const strip = screen.getByRole('button', {
    name: 'To-dos: 1 in progress · 2 pending · 1 completed',
  });
  expect(strip).toHaveAttribute('aria-expanded', 'false');
  expect(strip).toHaveAttribute('aria-controls', 'job-activity-window');
  fireEvent.click(strip);
  expect(toggle).toHaveBeenCalledOnce();
});

it('counts tasks that recorded no status, and draws nothing without tasks', () => {
  const { rerender } = render(
    <ComposerTodos overview={overview([undefined, undefined])} open toggle={() => {}} />,
  );
  expect(screen.getByRole('button', { name: 'To-dos: 2 total' })).toHaveAttribute(
    'aria-expanded',
    'true',
  );
  rerender(<ComposerTodos overview={{ subagents: [] }} open={false} toggle={() => {}} />);
  expect(screen.queryByRole('button')).not.toBeInTheDocument();
});

it('marks the strip for a moment when tasks arrive while the window is closed', () => {
  vi.useFakeTimers();
  try {
    const { rerender } = render(
      <ComposerTodos overview={overview(['pending'])} open={false} toggle={() => {}} />,
    );
    const strip = () => screen.getByRole('button', { name: /^To-dos:/ });
    expect(strip()).not.toHaveAttribute('data-fresh');
    rerender(
      <ComposerTodos overview={overview(['pending', 'pending'])} open={false} toggle={() => {}} />,
    );
    expect(strip()).toHaveAttribute('data-fresh', 'true');
    act(() => vi.advanceTimersByTime(3000));
    expect(strip()).not.toHaveAttribute('data-fresh');
    // With the window open, the reader already sees the new task.
    rerender(
      <ComposerTodos
        overview={overview(['pending', 'pending', 'pending'])}
        open
        toggle={() => {}}
      />,
    );
    expect(strip()).not.toHaveAttribute('data-fresh');
  } finally {
    vi.useRealTimers();
  }
});

it('lets the mark expire when the window opens and closes while it shows', () => {
  vi.useFakeTimers();
  try {
    const strip = () => screen.getByRole('button', { name: /^To-dos:/ });
    const view = (count: number, open: boolean) => (
      <ComposerTodos
        overview={overview(Array.from({ length: count }, () => 'pending'))}
        open={open}
        toggle={() => {}}
      />
    );
    const { rerender } = render(view(1, false));
    rerender(view(2, false));
    expect(strip()).toHaveAttribute('data-fresh', 'true');
    rerender(view(2, true));
    act(() => vi.advanceTimersByTime(1000));
    rerender(view(2, false));
    act(() => vi.advanceTimersByTime(3000));
    expect(strip()).not.toHaveAttribute('data-fresh');
  } finally {
    vi.useRealTimers();
  }
});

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
