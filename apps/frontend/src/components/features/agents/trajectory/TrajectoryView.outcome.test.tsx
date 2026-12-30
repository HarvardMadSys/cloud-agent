// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';

import { cleanup, fireEvent, render, screen, within } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it } from 'vitest';

import { LocaleProvider } from '@/components/providers/LocaleProvider';
import type { AgentJobApi } from '@/lib/api/agents';
import { LOCALE_STORAGE_KEY } from '@/lib/i18n/locales';
import { loadDictionary } from '@/lib/i18n/translate';
import { jobRow } from '@/test/agentJobs';
import { attemptLog, call, happened, text } from '@/test/trajectories';
import { Harness } from '@/test/trajectoryHarness';
import { OVERVIEW_EXPANDED_STORAGE_KEY } from './overviewPreference';

beforeEach(() => {
  localStorage.setItem(OVERVIEW_EXPANDED_STORAGE_KEY, '1');
});

afterEach(() => {
  cleanup();
  localStorage.clear();
});

describe('TrajectoryView: how a run ended', () => {
  /** A run that recovered from a failed call, and the host's count of failed calls after it. */
  const RUN = [
    attemptLog([
      call('Bash', { command: 'npm test' }, 'Exit code 1', { state: 'failed' }),
      text('all tests pass'),
      happened('error', { first: 'Exit code 1' }, { output: '2 tool calls failed' }),
    ]),
  ];
  const ended = (state: AgentJobApi['state'], cancel_requested = false) => (
    <Harness
      attempts={RUN}
      jobs={[jobRow({ id: 'ajob_1', turn_no: 1, state, current_attempt_id: 1, cancel_requested })]}
    />
  );
  const rowAndMark = (text: string) => {
    const row = screen.getByText(text).closest('button')!;
    const mark = document.querySelector(`[data-span-key="${row.dataset.stepKey}"]`);
    return { row, mark };
  };

  it('ends a completed run with its outcome and the errors it recovered from, without red', () => {
    render(ended('succeeded'));
    const { row, mark } = rowAndMark('2 recovered tool errors');
    expect(within(row).getByText('runtime')).toBeInTheDocument();
    expect(within(row).getByText('Completed')).toHaveClass('text-foreground');
    expect(within(row).queryByText('Failed')).toBeNull();
    expect(mark).not.toHaveClass('bg-status-error-mark');
    expect(mark).toHaveClass('bg-data-idle');
    expect(row.className).not.toMatch(/status-error/);
    expect(screen.getByRole('button', { name: 'Errors 1' })).toBeInTheDocument();
    const call = rowAndMark('Exit code 1');
    expect(within(call.row).getByText('Failed')).toHaveClass('text-status-error');
    expect(call.mark).toHaveClass('bg-status-error-mark');
    expect(call.row).toHaveClass('bg-status-error-tint/60');
  });

  it('keeps a failed run red, and names the failure once', () => {
    render(ended('failed'));
    const { row, mark } = rowAndMark('2 tool calls failed');
    expect(within(row).getAllByText('Failed')).toHaveLength(1);
    expect(within(row).getByText('Failed')).toHaveClass('text-status-error');
    expect(mark).toHaveClass('bg-status-error-mark');
    expect(row).toHaveClass('bg-status-error-tint/60');
  });

  it('ends a stopped run in grey', () => {
    render(ended('cancelled', true));
    const { row, mark } = rowAndMark('2 tool calls failed');
    expect(within(row).getByText('Stopped by you')).toHaveClass('text-foreground');
    expect(within(row).queryByText('Failed')).toBeNull();
    expect(mark).not.toHaveClass('bg-status-error-mark');
    expect(row.className).not.toMatch(/status-error/);
  });

  it('says the outcome in Chinese, and finds it by those words', async () => {
    await loadDictionary('zh-CN');
    localStorage.setItem(LOCALE_STORAGE_KEY, 'zh-CN');
    render(<LocaleProvider>{ended('succeeded')}</LocaleProvider>);
    const row = (await screen.findByText('2 次工具错误，已恢复')).closest('button')!;
    expect(within(row).getByText('已完成')).toBeInTheDocument();

    const search = screen.getByRole('searchbox', { name: '搜索步骤' });
    fireEvent.change(search, { target: { value: '已恢复' } });
    expect(screen.getByText('1/4')).toBeInTheDocument();
    fireEvent.change(search, { target: { value: 'recovered' } });
    expect(screen.getByText('没有与“recovered”匹配的步骤。')).toBeInTheDocument();
  });
});
