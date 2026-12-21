// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';

import { cleanup, render, screen } from '@testing-library/react';
import { afterEach, beforeAll, beforeEach, expect, it, vi } from 'vitest';

import { LocaleProvider } from '@/components/providers/LocaleProvider';
import { LOCALE_STORAGE_KEY } from '@/lib/i18n/locales';
import { loadDictionary } from '@/lib/i18n/translate';
import { RUNNING_JOB } from '@/test/agentJobs';

import { toDisplayJob } from '../adapt/jobAdapter';
import type { AgentJob } from '../types';
import { OutcomeCard, StoredTurnActions } from './RunOutcome';

// The card under a turn that stopped or failed says so, why, and what to do
// next, in the reader's language. `../JobDetail.test.tsx` covers the English.

// Chinese loads on demand, and these tests read it synchronously.
beforeAll(async () => {
  await loadDictionary('zh-CN');
});

beforeEach(() => {
  localStorage.clear();
  localStorage.setItem(LOCALE_STORAGE_KEY, 'zh-CN');
});
afterEach(cleanup);

/** A turn in `state` that changed a file, with no reason of its own recorded. */
function turn(state: 'cancelled' | 'failed', extra: Partial<AgentJob> = {}): AgentJob {
  return {
    ...toDisplayJob(
      { ...RUNNING_JOB, state, conversation_state: state === 'failed' ? 'failed' : 'idle' },
      {},
    ),
    diffFiles: ['src/app.ts'],
    ...extra,
  };
}

function card(job: AgentJob) {
  render(
    <LocaleProvider>
      <OutcomeCard job={job} onOpenDiff={vi.fn()} />
    </LocaleProvider>,
  );
}

it('says in Chinese that a run failed without a recorded reason, and what to do', async () => {
  card(turn('failed'));
  expect(await screen.findByText('运行失败')).toBeInTheDocument();
  expect(screen.getByText('这次运行在完成前停止，未记录失败详情。')).toBeInTheDocument();
  expect(screen.getByText('请先查看失败详情，再发送后续消息重试。')).toBeInTheDocument();
});

it('offers a stopped run’s ways on in Chinese, and says Changes is the whole workspace', async () => {
  const resume = vi.fn();
  render(
    <LocaleProvider>
      <OutcomeCard
        job={turn('cancelled')}
        onOpenDiff={vi.fn()}
        recovery={{
          resume: { run: resume, blocked: null, busy: false },
          retry: { run: vi.fn(), blocked: 'recovery.files', busy: false },
          fork: { runNumber: 1, onFork: vi.fn() },
        }}
      />
    </LocaleProvider>,
  );
  expect(
    await screen.findByText('「查看更改」显示的是这个任务工作区里的所有更改，而不只是这次运行的。'),
  ).toBeInTheDocument();
  screen.getByRole('button', { name: '继续' }).click();
  expect(resume).toHaveBeenCalledOnce();
  expect(screen.getByRole('button', { name: '重试' })).toHaveAttribute('aria-disabled', 'true');
  expect(screen.getByRole('button', { name: '从第 1 次运行 Fork' })).toBeInTheDocument();
});

it('says in Chinese that an earlier turn’s changes are the workspace as it is now', async () => {
  render(
    <LocaleProvider>
      <StoredTurnActions jobId="ajob_0" changes download={false} onOpenDiff={vi.fn()} />
    </LocaleProvider>,
  );
  const note = '显示的是工作区现在的状态，之后的运行可能已经改动过。';
  expect(await screen.findByText(note)).toBeInTheDocument();
  expect(screen.getByRole('button', { name: '查看更改' })).toHaveAccessibleDescription(note);
});
