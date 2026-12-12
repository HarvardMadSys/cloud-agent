// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';
import { cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { LocaleProvider } from '@/components/providers/LocaleProvider';
import type { CommandExecutionApi, ThreadCommandsApi } from '@/lib/api/agents';
import { getEventContent, getThreadContextCommands } from '@/lib/api/agents';
import { CommandExecutions } from './CommandExecutions';

vi.mock('@/lib/api/agents', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/lib/api/agents')>()),
  getThreadContextCommands: vi.fn(),
  getEventContent: vi.fn(),
}));

const mocked = vi.mocked(getThreadContextCommands);

function execution(
  index: number,
  overrides: Partial<CommandExecutionApi> = {},
): CommandExecutionApi {
  return {
    id: `1:c${index}`,
    job_id: 'j1',
    turn_no: 1,
    attempt_id: 1,
    attempt_no: 1,
    runtime: 'claude-code',
    tool: 'Bash',
    command: `grep -rn needle src/module-${index}.ts`,
    command_chars: 30,
    command_truncated: false,
    cwd: '/srv/app',
    status: index % 5 === 0 ? 'failed' : 'completed',
    exit_code: index % 5 === 0 ? 1 : 0,
    tool_error: false,
    background: false,
    superseded: false,
    duration_ms: index * 250,
    duration_basis: 'recorded',
    at: '2026-10-30T09:00:00Z',
    result_at: '2026-10-30T09:00:01Z',
    event_id: 100 + index,
    result_event_id: 500 + index,
    output_preview: 'match '.repeat(40),
    output_chars: 240,
    output_truncated: false,
    program: 'grep',
    parse_basis: 'executable',
    ...overrides,
  };
}

function page(rows: CommandExecutionApi[], next: string | null = null): ThreadCommandsApi {
  return {
    thread_id: 't1',
    generated_at: '2026-10-30T09:10:00Z',
    slow_cutoff_ms: 10_000,
    summary: {
      total: rows.length,
      settled: rows.length,
      failed: 1,
      failure_rate: 1 / rows.length,
      running: 0,
      unknown: 0,
      cumulative_ms: rows.reduce((sum, row) => sum + (row.duration_ms ?? 0), 0),
      durations_known: rows.length,
      durations_missing: 0,
      duration_basis: 'recorded',
      background: 0,
    },
    coverage: {
      executions_total: rows.length,
      executions_covered: rows.length,
      truncated: false,
      turns: 1,
      attempts: 1,
      copied_jobs_excluded: 0,
      unsupported_runtimes: [],
      results_partial: false,
    },
    counts: { all: rows.length, failed: 1, slow: 1, background: 0 },
    attention: {
      slowest: rows.at(-1) ?? null,
      failing: { name: 'grep', count: 1, share: 1, fallback: false },
      repeats: { command: rows[0].command, count: 2 },
      background: 0,
    },
    programs: Array.from({ length: 14 }, (_, index) => ({
      name: `program-${index}`,
      count: 14 - index,
      share: (14 - index) / 14,
      fallback: false,
    })),
    executions: rows,
    page: { total: rows.length, returned: rows.length, limit: 100, next_cursor: next },
    filter: 'all',
    sort: 'latest',
    q: '',
    program: null,
  };
}

function renderSection() {
  return render(
    <LocaleProvider>
      <CommandExecutions
        jobId="j1"
        conversationKey="t1"
        onOpenPoint={vi.fn()}
        onOpenTurn={vi.fn()}
      />
    </LocaleProvider>,
  );
}

/** The card: the bordered box that bounds the whole section. */
function card(): HTMLElement {
  const heading = screen.getByRole('heading', { name: 'Command Executions' });
  return heading.closest('.ui-card') as HTMLElement;
}

beforeEach(() => {
  localStorage.clear();
  mocked.mockReset();
  vi.mocked(getEventContent).mockReset();
});

afterEach(cleanup);

describe('compact Command Executions card', () => {
  it('bounds the card and scrolls the list inside it, not the page', async () => {
    mocked.mockResolvedValue(page(Array.from({ length: 40 }, (_, index) => execution(index))));
    renderSection();
    // The card's heading renders before the first page; wait for the rows.
    const list = await screen.findByRole('list', { name: 'Command Executions' });
    const panel = card();
    // The card owns a bounded height (DSH's 560px) and hides overflow.
    expect(panel.className).toContain('max-h-[560px]');
    expect(panel.className).toContain('overflow-hidden');
    // The list is its own scroll container with overscroll containment.
    expect(list.className).toContain('overflow-y-auto');
    expect(list.className).toContain('overscroll-contain');
    expect(list.className).toContain('flex-1');
    expect(list.className).toContain('min-h-[120px]');
  });

  it('shows an initial read failure and its retry with the rail collapsed', async () => {
    mocked.mockRejectedValueOnce(new Error('backend down'));
    mocked.mockResolvedValue(page([execution(0)]));
    renderSection();
    // The rail starts collapsed, so the alert must live in the main column.
    expect(screen.getByRole('button', { name: 'Details' })).toHaveAttribute(
      'aria-expanded',
      'false',
    );
    const alert = await screen.findByRole('alert');
    expect(alert).toHaveTextContent('Command executions could not be read.');
    fireEvent.click(within(alert).getByRole('button', { name: 'Try again' }));
    await waitFor(() => expect(screen.queryByRole('alert')).toBeNull());
    expect(await screen.findByRole('list', { name: 'Command Executions' })).toBeInTheDocument();
  });

  it('keeps tool-error, superseded and truncated-command facts once expanded', async () => {
    const row = execution(0, {
      status: 'failed',
      exit_code: 0,
      tool_error: true,
      superseded: true,
      command_truncated: true,
    });
    mocked.mockResolvedValue(page([row]));
    renderSection();
    const list = await screen.findByRole('list', { name: 'Command Executions' });
    const item = within(list).getAllByRole('listitem')[0];
    // Collapsed: the facts are still reachable from the row's tooltip.
    const toggle = within(item).getByRole('button', { expanded: false });
    expect(within(item).getByText(/!|↻/)).toHaveAttribute(
      'title',
      expect.stringContaining('tool error'),
    );
    fireEvent.click(toggle);
    const details = within(item).getByLabelText('Execution details');
    expect(within(details).getByText('tool error')).toBeInTheDocument();
    expect(within(details).getByText(/From an attempt a retry replaced/)).toBeInTheDocument();
    expect(
      within(details).getByText('The recorded command is longer than shown.'),
    ).toBeInTheDocument();
  });

  it('collapses the rail on a narrow card and keeps the list primary', async () => {
    mocked.mockResolvedValue(page([execution(0)]));
    renderSection();
    // Collapsed with its contents loaded, not merely before they arrive.
    await screen.findByRole('heading', { name: 'Attention' });
    const toggle = screen.getByRole('button', { name: 'Details' });
    const rail = document.getElementById(toggle.getAttribute('aria-controls')!)!;
    expect(toggle).toHaveAttribute('aria-expanded', 'false');
    expect(rail.className).toContain('hidden');
    // The list is still shown with the rail collapsed.
    expect(screen.getByRole('list', { name: 'Command Executions' })).toBeInTheDocument();
    fireEvent.click(toggle);
    expect(toggle).toHaveAttribute('aria-expanded', 'true');
    expect(rail.className).toContain('flex');
    expect(screen.getByRole('heading', { name: 'Attention' })).toBeInTheDocument();
  });
});
