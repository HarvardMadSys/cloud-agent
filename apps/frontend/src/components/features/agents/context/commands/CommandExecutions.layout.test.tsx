// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';
import { cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { LocaleProvider } from '@/components/providers/LocaleProvider';
import type { CommandExecutionApi } from '@/lib/api/agents';
import { getThreadContextCommands } from '@/lib/api/agents';
import { SCROLL_AREA } from '@/components/ui/ScrollArea';
import { command, commandsPage } from '@/test/contextCalls';
import { CommandExecutions } from './CommandExecutions';

vi.mock('@/lib/api/agents', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/lib/api/agents')>()),
  getThreadContextCommands: vi.fn(),
}));

const mocked = vi.mocked(getThreadContextCommands);

const page = (rows: CommandExecutionApi[]) =>
  commandsPage(rows, {
    attention: { ...commandsPage(rows).attention, failing: { name: 'grep', count: 1 } },
  });

function renderSection() {
  return render(
    <LocaleProvider>
      <CommandExecutions jobId="j1" active={false} onOpenPoint={vi.fn()} onOpenTurn={vi.fn()} />
    </LocaleProvider>,
  );
}

function card(): HTMLElement {
  const heading = screen.getByRole('heading', { name: 'Command executions' });
  return heading.closest('section')!.querySelector('[data-command-panel]') as HTMLElement;
}

beforeEach(() => {
  localStorage.clear();
  mocked.mockReset();
});

afterEach(cleanup);

describe('compact Command executions card', () => {
  it('bounds the card and scrolls the list inside it, not the page', async () => {
    mocked.mockResolvedValue(
      page(Array.from({ length: 40 }, (_, no) => command({ span_id: `1:${no}` }))),
    );
    renderSection();
    // The card's heading renders before the first page; wait for the rows.
    const list = await screen.findByRole('list', { name: 'Command executions' });
    const panel = card();
    expect(panel.className).toContain('max-h-[560px]');
    expect(panel.className).toContain('overflow-hidden');
    expect(list.className).toContain(SCROLL_AREA);
    expect(list.className).toContain('flex-1');
    expect(list.className).toContain('min-h-[120px]');
  });

  it('shows an initial read failure and its retry with the rail collapsed', async () => {
    mocked.mockRejectedValueOnce(new Error('backend down'));
    mocked.mockResolvedValue(page([command()]));
    renderSection();
    // The rail starts collapsed, so the alert must live in the main column.
    expect(screen.getByRole('button', { name: 'Details' })).toHaveAttribute(
      'aria-expanded',
      'false',
    );
    const alert = await screen.findByRole('alert');
    expect(alert).toHaveTextContent('Command executions could not be read.');
    fireEvent.click(within(alert).getByRole('button', { name: 'Retry' }));
    await waitFor(() => expect(screen.queryByRole('alert')).toBeNull());
    expect(await screen.findByRole('list', { name: 'Command executions' })).toBeInTheDocument();
  });

  it('keeps tool-error, superseded and truncated-command facts once expanded', async () => {
    const row = command({
      status: 'failed',
      exit_code: 0,
      superseded: true,
      command_truncated: true,
    });
    mocked.mockResolvedValue(page([row]));
    renderSection();
    const list = await screen.findByRole('list', { name: 'Command executions' });
    const item = within(list).getAllByRole('listitem')[0];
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
    mocked.mockResolvedValue(page([command()]));
    renderSection();
    // Collapsed with its contents loaded, not merely before they arrive.
    await screen.findByRole('heading', { name: 'Attention' });
    const toggle = screen.getByRole('button', { name: 'Details' });
    const rail = document.getElementById(toggle.getAttribute('aria-controls')!)!;
    expect(toggle).toHaveAttribute('aria-expanded', 'false');
    expect(rail.className).toContain('hidden');
    expect(screen.getByRole('list', { name: 'Command executions' })).toBeInTheDocument();
    fireEvent.click(toggle);
    expect(toggle).toHaveAttribute('aria-expanded', 'true');
    expect(rail.className).toContain('flex');
    expect(screen.getByRole('heading', { name: 'Attention' })).toBeInTheDocument();
  });
});
