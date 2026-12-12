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
  expect(screen.getByText('本轮在完成前停止，未记录失败详情。')).toBeInTheDocument();
  expect(screen.getByText('请先查看失败详情，再发送后续消息重试。')).toBeInTheDocument();
});
