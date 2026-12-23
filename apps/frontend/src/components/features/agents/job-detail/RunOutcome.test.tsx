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
import { OutcomeCard } from './RunOutcome';

// `../JobDetail.test.tsx` covers the English.

// Loaded first: these tests read Chinese synchronously.
beforeAll(async () => {
  await loadDictionary('zh-CN');
});

beforeEach(() => {
  localStorage.clear();
  localStorage.setItem(LOCALE_STORAGE_KEY, 'zh-CN');
});
afterEach(cleanup);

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

it('says in Chinese that a run failed without a recorded reason, and nothing more', async () => {
  card(turn('failed'));
  expect(await screen.findByText('运行失败')).toBeInTheDocument();
  expect(screen.getByText('这次运行在完成前停止，未记录失败详情。')).toBeInTheDocument();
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
  (await screen.findByRole('button', { name: '关于运行已停止' })).click();
  expect(await screen.findByRole('dialog')).toHaveTextContent(
    '「查看更改」显示的是这个任务工作区里的所有更改，而不只是这次运行的。',
  );
  screen.getByRole('button', { name: '继续' }).click();
  expect(resume).toHaveBeenCalledOnce();
  expect(screen.getByRole('button', { name: '重试' })).toHaveAttribute('aria-disabled', 'true');
  expect(screen.getByRole('button', { name: '从第 1 次运行 Fork' })).toBeInTheDocument();
});
