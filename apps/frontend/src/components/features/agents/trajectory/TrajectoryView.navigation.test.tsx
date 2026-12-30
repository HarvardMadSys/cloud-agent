// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';

import { cleanup, fireEvent, render, screen, within } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';

import type { AgentJobApi } from '@/lib/api/agents';
import type { AttemptLog } from '@/lib/api/agents/spans';
import { jobRow } from '@/test/agentJobs';
import { attemptLog, call, ownerMessage, text } from '@/test/trajectories';
import { Harness } from '@/test/trajectoryHarness';
import { OVERVIEW_EXPANDED_STORAGE_KEY } from './overviewPreference';

const toast = vi.hoisted(() => ({ success: vi.fn(), error: vi.fn() }));
vi.mock('react-hot-toast', () => ({ default: toast }));

afterEach(() => {
  cleanup();
  vi.clearAllMocks();
  localStorage.clear();
});

const turnOf = (turnNo: number, prompt: string): AgentJobApi =>
  jobRow({
    id: `job-${turnNo}`,
    turn_no: turnNo,
    state: 'succeeded',
    current_attempt_id: turnNo,
    task_prompt: prompt,
  });
const JOBS = [turnOf(1, 'Build the project'), turnOf(2, 'Now add the dependency')];

const failed = { state: 'failed' } as const;
const FAILED_BUILD = [
  text('Building it.'),
  call('Bash', { command: 'make' }, 'make: *** Error 2', failed),
];

/** Two runs: a build that fails and a steer, then a read and a failed pip install. */
const ATTEMPTS = [
  attemptLog([...FAILED_BUILD, ownerMessage('Use the release profile.')], {
    attempt_id: 1,
    job_id: 'job-1',
  }),
  attemptLog(
    [
      text('Reading the manifest.'),
      call('Read', { path: 'Cargo.toml' }, '[package]'),
      call('Bash', { command: 'pip install x' }, 'No matching', failed),
    ],
    { attempt_id: 2, job_id: 'job-2', turn_no: 2 },
  ),
];

/** The keys of the steps of the two runs. */
const [MAKE, READ, PIP] = ['1:2', '2:2', '2:3'];

const show = (attempts: AttemptLog[] = ATTEMPTS) =>
  render(<Harness attempts={attempts} jobs={JOBS} />);

const list = () => screen.getByRole('region', { name: 'Trajectory' });
const rows = () =>
  [...list().querySelectorAll<HTMLElement>('[data-step-key]')].map((row) => row.textContent);
/** The rows a search or a chip keeps, without the rows shown as their context. */
const matches = () =>
  [...list().querySelectorAll<HTMLElement>('[data-step-key]:not([data-context-row])')].map(
    (row) => row.textContent,
  );
const row = (key: string) => list().querySelector<HTMLElement>(`[data-step-key="${key}"]`)!;
const selected = () =>
  list().querySelector<HTMLElement>('[data-step-key][aria-current="true"]')?.dataset.stepKey ?? '';
const chips = () => within(screen.getByRole('group', { name: 'Show only' }));
/** An overview lane's name, which is also its chip's name. */
const laneButton = (name: string) =>
  screen
    .getAllByRole('button', { name })
    .find((button) => !button.closest('[aria-label="Show only"]'))!;
const press = (key: string, init: KeyboardEventInit = {}, target: Element = document.body) =>
  fireEvent.keyDown(target, { key, bubbles: true, ...init });

describe('the step list’s filters', () => {
  it('count each chip’s steps, and Errors keeps the failed steps a text search misses', () => {
    show();

    expect(chips().getByRole('button', { name: 'Errors 2' })).toHaveAttribute(
      'aria-pressed',
      'false',
    );
    expect(
      chips()
        .getAllByRole('button')
        .map((chip) => chip.textContent),
    ).toEqual(['Errors 2', 'User 3', 'Assistant 2', 'Tools 3', 'Other 0']);

    // Neither failed row says "failed", so the search finds neither.
    fireEvent.change(screen.getByRole('searchbox', { name: 'Search steps' }), {
      target: { value: 'failed' },
    });
    expect(rows()).toEqual([]);
    fireEvent.change(screen.getByRole('searchbox', { name: 'Search steps' }), {
      target: { value: '' },
    });

    fireEvent.click(chips().getByRole('button', { name: 'Errors 2' }));
    expect(chips().getByRole('button', { name: 'Errors 2' })).toHaveAttribute(
      'aria-pressed',
      'true',
    );
    expect(matches()).toEqual([
      expect.stringContaining('make'),
      expect.stringContaining('pip install'),
    ]);
    expect(rows()).toEqual([
      expect.stringMatching(/^Context, not a match: .*Building it\./),
      expect.stringContaining('make'),
      expect.stringMatching(/^Context, not a match: .*Use the release profile\./),
      expect.stringMatching(/^Context, not a match: .*Cargo\.toml/),
      expect.stringContaining('pip install'),
    ]);
    expect(screen.getByText('2 of 8')).toBeInTheDocument();

    fireEvent.click(chips().getByRole('button', { name: 'Errors 2' }));
    expect(rows()).toHaveLength(8);
  });

  it('keep the steer with the user’s messages, and say when nothing matches', () => {
    show();

    fireEvent.click(chips().getByRole('button', { name: 'User 3' }));
    expect(matches()).toEqual([
      expect.stringContaining('Build the project'),
      expect.stringContaining('Use the release profile.'),
      expect.stringContaining('Now add the dependency'),
    ]);

    fireEvent.change(screen.getByRole('searchbox', { name: 'Search steps' }), {
      target: { value: 'manifest' },
    });
    expect(screen.getByText('No step matches “manifest”.')).toBeInTheDocument();
    fireEvent.change(screen.getByRole('searchbox', { name: 'Search steps' }), {
      target: { value: '' },
    });
    fireEvent.click(chips().getByRole('button', { name: 'User 3' }));
    fireEvent.click(chips().getByRole('button', { name: 'Errors 2' }));
    expect(screen.queryByText(/No step matches/)).not.toBeInTheDocument();
  });

  it('are applied by the overview’s lane names, which show the chip is on', () => {
    localStorage.setItem(OVERVIEW_EXPANDED_STORAGE_KEY, '1');
    show();
    const lane = laneButton('Tools 3');
    expect(lane).toHaveAttribute('aria-pressed', 'false');

    fireEvent.click(lane);
    expect(matches()).toEqual([
      expect.stringContaining('make'),
      expect.stringContaining('Cargo.toml'),
      expect.stringContaining('pip install'),
    ]);
    expect(lane).toHaveAttribute('aria-pressed', 'true');
    expect(chips().getByRole('button', { name: 'Tools 3' })).toHaveAttribute(
      'aria-pressed',
      'true',
    );

    fireEvent.click(chips().getByRole('button', { name: 'Assistant 2' }));
    expect(lane).toHaveAttribute('aria-pressed', 'false');
    expect(screen.getAllByRole('button', { name: 'Assistant 2', pressed: true })).toHaveLength(2);
    fireEvent.click(laneButton('User 3'));
    expect(chips().getByRole('button', { name: 'User 3' })).toHaveAttribute('aria-pressed', 'true');
  });

  it('mark a failed row with a red edge and tint, selected or not', () => {
    show();
    const failed = row(PIP);
    const passed = row(READ);

    expect(failed.className).toContain('shadow-[inset_3px_0_0_0_rgb(var(--ui-status-error-mark))]');
    expect(failed.className).toContain('bg-status-error-tint/60');
    expect(passed.className).not.toMatch(/status-error/);

    fireEvent.click(failed);
    expect(failed.className).toContain('shadow-[inset_3px_0_0_0_rgb(var(--ui-status-error-mark))]');
    expect(failed).toHaveClass('bg-status-error-tint');
  });
});

describe('an edit that had nothing to change', () => {
  /** The first run again, with an edit the runtime answered had nothing to change. */
  const edit = call(
    'Edit',
    { file_path: 'Makefile', old_string: 'a', new_string: 'a' },
    '<tool_use_error>No changes to make: old_string and new_string are exactly the same.</tool_use_error>',
    { facts: { status: 'skipped' }, data: { is_error: true } },
  );
  const SKIPPED = attemptLog([...FAILED_BUILD, edit], { attempt_id: 1, job_id: 'job-1' });

  it('reads Skipped in grey and is no error, while a failed call stays red', () => {
    show([SKIPPED]);
    const skipped = row('1:3');
    const failed = row(MAKE);

    expect(within(skipped).getByText('Skipped')).toHaveClass('text-muted');
    expect(within(skipped).queryByText('Failed')).not.toBeInTheDocument();
    expect(skipped).toHaveTextContent('no change');
    expect(skipped).not.toHaveTextContent('No changes to make');
    expect(skipped.className).not.toMatch(/status-error/);
    expect(within(failed).getByText('Failed')).toBeInTheDocument();
    expect(chips().getByRole('button', { name: 'Errors 1' })).toBeInTheDocument();

    press('e');
    press('e');
    expect(selected()).toBe(MAKE);
  });
});

describe('the Trajectory’s keys', () => {
  it('move through the listed steps and runs, and to the next failed step', () => {
    show();

    press('j');
    expect(selected()).toBe('user:job-1');
    press('j');
    press('j');
    expect(selected()).toBe(MAKE);
    press('k');
    expect(selected()).toBe('1:1');

    press(']');
    expect(selected()).toBe('user:job-2');
    press('[');
    expect(selected()).toBe('user:job-1');

    press('e');
    expect(selected()).toBe(MAKE);
    press('e');
    expect(selected()).toBe(PIP);
    press('e');
    expect(selected()).toBe(MAKE);
  });

  it('move through the steps a chip keeps', () => {
    show();
    fireEvent.click(chips().getByRole('button', { name: 'Tools 3' }));

    press('j');
    press('j');
    expect(selected()).toBe(READ);
  });

  it('move on from a step the chip hides, from where that step is', () => {
    show();
    // The second run's model message, then the Tools chip, which hides it.
    fireEvent.click(screen.getByRole('button', { name: /Reading the manifest/ }));
    fireEvent.click(chips().getByRole('button', { name: 'Tools 3' }));

    press('[');
    expect(selected()).toBe(MAKE);

    fireEvent.click(chips().getByRole('button', { name: 'Tools 3' }));
    fireEvent.click(screen.getByRole('button', { name: /Use the release profile/ }));
    fireEvent.click(chips().getByRole('button', { name: 'Errors 2' }));
    // e goes on to the failure after the hidden steer, not back to the top.
    press('e');
    expect(selected()).toBe(PIP);
  });

  it('leave a text field, a chord and a modified key alone', () => {
    show();
    const search = screen.getByRole('searchbox', { name: 'Search steps' });

    expect(press('j', {}, search)).toBe(true);
    expect(press('j', { ctrlKey: true })).toBe(true);
    expect(press('j', { metaKey: true })).toBe(true);
    expect(press('J', { shiftKey: true })).toBe(true);
    expect(selected()).toBe('');

    expect(press('j')).toBe(false);
    expect(selected()).toBe('user:job-1');
  });

  it('leave a key that has nothing to do to others', () => {
    show();

    expect(press('c')).toBe(true);
    expect(press('k')).toBe(false);
    // k from no selection went to the last step; there is none after it.
    expect(press('j')).toBe(true);
    expect(press(']')).toBe(true);
    expect(selected()).toBe(PIP);
  });

  it('copy the selected step’s records', async () => {
    const writeText = vi.fn().mockResolvedValue(undefined);
    Object.defineProperty(navigator, 'clipboard', { value: { writeText }, configurable: true });
    show();

    press('c');
    expect(writeText).not.toHaveBeenCalled();

    press('e');
    press('c');
    await vi.waitFor(() => expect(toast.success).toHaveBeenCalledWith('Step records copied'));
    const records = (writeText.mock.calls[0][0] as string)
      .split('\n')
      .map((line) => JSON.parse(line));
    expect(records).toEqual([ATTEMPTS[0].spans[1]]);
  });

  it('list themselves on ?, and Escape closes the list and nothing behind it', () => {
    const behind = vi.fn();
    window.addEventListener('keydown', behind);
    try {
      show();

      press('?', { shiftKey: true });
      const dialog = screen.getByRole('dialog', { name: 'Keyboard shortcuts' });
      expect(within(dialog).getByText('Next failed step')).toBeInTheDocument();
      expect(within(dialog).getByText('First step of the next run')).toBeInTheDocument();
      expect(within(dialog).getByText('Esc').closest('div')).toHaveTextContent(
        'Close this list, then the step detailsEsc',
      );
      press('j', {}, within(dialog).getByRole('button', { name: 'Close' }));
      expect(selected()).toBe('');

      behind.mockClear();
      press('Escape', {}, within(dialog).getByRole('button', { name: 'Close' }));
      expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
      expect(behind).not.toHaveBeenCalled();

      fireEvent.click(screen.getByRole('button', { name: 'Keyboard shortcuts' }));
      expect(screen.getByRole('dialog', { name: 'Keyboard shortcuts' })).toBeInTheDocument();
    } finally {
      window.removeEventListener('keydown', behind);
    }
  });
});
