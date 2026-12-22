// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';

import { cleanup, fireEvent, render, screen, within } from '@testing-library/react';
import { useMemo, useState } from 'react';
import { afterEach, describe, expect, it, vi } from 'vitest';

import type { AgentThreadEventApi } from '@/lib/api/agents';
import { OVERVIEW_EXPANDED_STORAGE_KEY } from './overviewPreference';
import { TrajectoryView } from './TrajectoryView';
import type { StepFilter } from './trajectoryNavigation';
import { buildTrajectorySteps, type StoredEvent, type TurnContext } from './trajectorySteps';

const toast = vi.hoisted(() => ({ success: vi.fn(), error: vi.fn() }));
vi.mock('react-hot-toast', () => ({ default: toast }));

afterEach(() => {
  cleanup();
  vi.clearAllMocks();
  localStorage.clear();
});

function stored(
  id: number,
  event_type: string,
  payload: Record<string, unknown>,
  over: Partial<AgentThreadEventApi> = {},
): AgentThreadEventApi {
  return {
    id,
    job_id: 'job-1',
    turn_no: 1,
    attempt_id: 1,
    seq: id,
    event_type,
    payload,
    created_at: '2026-08-19T10:00:00.000Z',
    ...over,
  };
}

const SECOND = { job_id: 'job-2', turn_no: 2 };

/** Two runs: a build that fails and a steer, then a read and a failed pip install. */
const EVENTS = [
  stored(1, 'message', { text: 'Building it.', usage_id: 'm1' }),
  stored(2, 'tool_use', { id: 't1', name: 'Bash', input: { command: 'make' } }),
  stored(3, 'tool_result', { tool_use_id: 't1', content: 'make: *** Error 2', is_error: true }),
  stored(4, 'user_message', { text: 'Use the release profile.' }),
  stored(5, 'message', { text: 'Reading the manifest.', usage_id: 'm2' }, SECOND),
  stored(6, 'tool_use', { id: 't1', name: 'Read', input: { path: 'Cargo.toml' } }, SECOND),
  stored(7, 'tool_result', { tool_use_id: 't1', content: '[package]' }, SECOND),
  stored(8, 'tool_use', { id: 't2', name: 'Bash', input: { command: 'pip install x' } }, SECOND),
  stored(9, 'tool_result', { tool_use_id: 't2', content: 'No matching', is_error: true }, SECOND),
];

/** Each run's prompt, which the page reads from the run's row. */
const CONTEXT: TurnContext = {
  isAttemptActive: () => false,
  inputs: [
    { jobId: 'job-1', turnNo: 1, text: 'Build the project', at: null },
    { jobId: 'job-2', turnNo: 2, text: 'Now add the dependency', at: null },
  ],
};

/** The page's part: it holds the query and the selection. */
function Harness({ events = EVENTS }: { events?: StoredEvent[] }) {
  const [query, setQuery] = useState('');
  const [filter, setFilter] = useState<StepFilter | null>(null);
  const [selected, setSelected] = useState<string | null>(null);
  const steps = useMemo(() => buildTrajectorySteps(events, CONTEXT), [events]);
  return (
    <>
      <TrajectoryView
        events={events}
        steps={steps}
        query={query}
        onQueryChange={setQuery}
        filter={filter}
        onFilterChange={setFilter}
        selectedKey={selected}
        onSelectStep={setSelected}
        onOpenRun={vi.fn()}
      />
      <output data-testid="selected">{selected ?? ''}</output>
    </>
  );
}

const list = () => screen.getByRole('region', { name: 'Trajectory' });
/** The rows the list shows, by what each says. */
const rows = () =>
  [...list().querySelectorAll<HTMLElement>('[data-step-key]')].map((row) => row.textContent);
/** The rows a search or a chip keeps, without the rows shown as their context. */
const matches = () =>
  [...list().querySelectorAll<HTMLElement>('[data-step-key]:not([data-context-row])')].map(
    (row) => row.textContent,
  );
const selected = () => screen.getByTestId('selected').textContent;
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
    render(<Harness />);

    expect(chips().getByRole('button', { name: 'Errors 2' })).toHaveAttribute(
      'aria-pressed',
      'false',
    );
    // The lane chips, in the overview's order, count every step once.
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
    // Each with the step before and after it, faded and named as context.
    expect(rows()).toEqual([
      expect.stringMatching(/^Context, not a match: .*Building it\./),
      expect.stringContaining('make'),
      expect.stringMatching(/^Context, not a match: .*Use the release profile\./),
      expect.stringMatching(/^Context, not a match: .*Cargo\.toml/),
      expect.stringContaining('pip install'),
    ]);
    expect(screen.getByText('2 of 8')).toBeInTheDocument();

    // Pressed again, the chip lets every step back.
    fireEvent.click(chips().getByRole('button', { name: 'Errors 2' }));
    expect(rows()).toHaveLength(8);
  });

  it('keep the steer with the user’s messages, and say when nothing matches', () => {
    render(<Harness />);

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
    // The lane names are in the open overview; it starts folded to a strip.
    localStorage.setItem(OVERVIEW_EXPANDED_STORAGE_KEY, '1');
    render(<Harness />);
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

    // The chip and the lane are one filter.
    fireEvent.click(chips().getByRole('button', { name: 'Assistant 2' }));
    expect(lane).toHaveAttribute('aria-pressed', 'false');
    expect(screen.getAllByRole('button', { name: 'Assistant 2', pressed: true })).toHaveLength(2);
    // The user's lane has its chip too.
    fireEvent.click(laneButton('User 3'));
    expect(chips().getByRole('button', { name: 'User 3' })).toHaveAttribute('aria-pressed', 'true');
  });

  it('mark a failed row with a red edge and tint, selected or not', () => {
    render(<Harness />);
    const failed = list().querySelector<HTMLElement>('[data-step-key="tool:job-2:1:t2"]')!;
    const passed = list().querySelector<HTMLElement>('[data-step-key="tool:job-2:1:t1"]')!;

    expect(failed.className).toContain('shadow-[inset_3px_0_0_0_theme(colors.rose.500)]');
    expect(failed.className).toContain('bg-rose-50/70');
    expect(passed.className).not.toMatch(/rose/);

    fireEvent.click(failed);
    expect(failed.className).toContain('shadow-[inset_3px_0_0_0_theme(colors.rose.500)]');
    expect(failed.className).toContain('bg-rose-100');
  });
});

describe('an edit that had nothing to change', () => {
  /** The first run again, with an edit the runtime answered had nothing to change. */
  const SKIPPED = [
    ...EVENTS.slice(0, 3),
    stored(10, 'tool_use', {
      id: 't3',
      name: 'Edit',
      input: { file_path: 'Makefile', old_string: 'a', new_string: 'a' },
    }),
    stored(11, 'tool_result', {
      tool_use_id: 't3',
      content:
        '<tool_use_error>No changes to make: old_string and new_string are exactly the same.</tool_use_error>',
      is_error: true,
      native_tool_status: 'skipped',
    }),
  ];

  it('reads Skipped in grey and is no error, while a failed call stays red', () => {
    render(<Harness events={SKIPPED} />);
    const skipped = list().querySelector<HTMLElement>('[data-step-key="tool:job-1:1:t3"]')!;
    const failed = list().querySelector<HTMLElement>('[data-step-key="tool:job-1:1:t1"]')!;

    expect(within(skipped).getByText('Skipped')).toHaveClass('text-muted');
    expect(within(skipped).queryByText('Failed')).not.toBeInTheDocument();
    // Its change reads "no change"; the runtime's answer is left to the inspector.
    expect(skipped).toHaveTextContent('no change');
    expect(skipped).not.toHaveTextContent('No changes to make');
    expect(skipped.className).not.toMatch(/rose/);
    expect(within(failed).getByText('Failed')).toBeInTheDocument();
    expect(chips().getByRole('button', { name: 'Errors 1' })).toBeInTheDocument();

    // e passes over it to the call that failed.
    press('e');
    press('e');
    expect(selected()).toBe('tool:job-1:1:t1');
  });
});

describe('the Trajectory’s keys', () => {
  it('move through the listed steps and runs, and to the next failed step', () => {
    render(<Harness />);

    press('j');
    expect(selected()).toBe('user:job-1');
    press('j');
    press('j');
    expect(selected()).toBe('tool:job-1:1:t1');
    press('k');
    expect(selected()).toBe('assistant:job-1:1:m1');

    press(']');
    expect(selected()).toBe('user:job-2');
    press('[');
    expect(selected()).toBe('user:job-1');

    press('e');
    expect(selected()).toBe('tool:job-1:1:t1');
    press('e');
    expect(selected()).toBe('tool:job-2:1:t2');
    press('e');
    expect(selected()).toBe('tool:job-1:1:t1');
  });

  it('move through the steps a chip keeps', () => {
    render(<Harness />);
    fireEvent.click(chips().getByRole('button', { name: 'Tools 3' }));

    press('j');
    press('j');
    expect(selected()).toBe('tool:job-2:1:t1');
  });

  it('move on from a step the chip hides, from where that step is', () => {
    render(<Harness />);
    // The second run's model message, then the Tools chip, which hides it.
    fireEvent.click(screen.getByRole('button', { name: /Reading the manifest/ }));
    fireEvent.click(chips().getByRole('button', { name: 'Tools 3' }));

    press('[');
    expect(selected()).toBe('tool:job-1:1:t1');

    fireEvent.click(chips().getByRole('button', { name: 'Tools 3' }));
    fireEvent.click(screen.getByRole('button', { name: /Use the release profile/ }));
    fireEvent.click(chips().getByRole('button', { name: 'Errors 2' }));
    // e goes on to the failure after the hidden steer, not back to the top.
    press('e');
    expect(selected()).toBe('tool:job-2:1:t2');
  });

  it('leave a text field, a chord and a modified key alone', () => {
    render(<Harness />);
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
    render(<Harness />);

    // Nothing is selected, so there is nothing to copy.
    expect(press('c')).toBe(true);
    expect(press('k')).toBe(false);
    // k from no selection went to the last step; there is none after it.
    expect(press('j')).toBe(true);
    expect(press(']')).toBe(true);
    expect(selected()).toBe('tool:job-2:1:t2');
  });

  it('copy the selected step’s records', async () => {
    const writeText = vi.fn().mockResolvedValue(undefined);
    Object.defineProperty(navigator, 'clipboard', { value: { writeText }, configurable: true });
    render(<Harness />);

    press('c');
    expect(writeText).not.toHaveBeenCalled();

    press('e');
    press('c');
    await vi.waitFor(() => expect(toast.success).toHaveBeenCalledWith('Step records copied'));
    const records = (writeText.mock.calls[0][0] as string)
      .split('\n')
      .map((line) => JSON.parse(line));
    expect(records.map((record) => record.id)).toEqual([2, 3]);
  });

  it('list themselves on ?, and Escape closes the list and nothing behind it', () => {
    const behind = vi.fn();
    window.addEventListener('keydown', behind);
    try {
      render(<Harness />);

      press('?', { shiftKey: true });
      const dialog = screen.getByRole('dialog', { name: 'Keyboard shortcuts' });
      expect(within(dialog).getByText('Next failed step')).toBeInTheDocument();
      expect(within(dialog).getByText('First step of the next run')).toBeInTheDocument();
      // Escape closes this list first, so its row does not say it closes the details.
      expect(within(dialog).getByText('Esc').closest('div')).toHaveTextContent(
        'Close this list, then the step detailsEsc',
      );
      // Keys go to the dialog while it is open.
      press('j', {}, within(dialog).getByRole('button', { name: 'Close' }));
      expect(selected()).toBe('');

      behind.mockClear();
      press('Escape', {}, within(dialog).getByRole('button', { name: 'Close' }));
      expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
      expect(behind).not.toHaveBeenCalled();

      // The list's own button opens it too.
      fireEvent.click(screen.getByRole('button', { name: 'Keyboard shortcuts' }));
      expect(screen.getByRole('dialog', { name: 'Keyboard shortcuts' })).toBeInTheDocument();
    } finally {
      window.removeEventListener('keydown', behind);
    }
  });
});
