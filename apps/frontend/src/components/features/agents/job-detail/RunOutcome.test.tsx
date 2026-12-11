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

it('says in Chinese that a run stopped, how to go on, and offers its changes', async () => {
  card(turn('cancelled'));
  expect(await screen.findByText('运行已停止')).toBeInTheDocument();
  expect(screen.getByText('发送后续消息，以继续处理已保存的中间改动。')).toBeInTheDocument();
  expect(screen.getByRole('button', { name: '查看更改' })).toBeInTheDocument();
});

it('says in Chinese that a run failed without a recorded reason, and what to do', async () => {
  card(turn('failed'));
  expect(await screen.findByText('运行失败')).toBeInTheDocument();
  expect(screen.getByText('本轮在完成前停止，未记录失败详情。')).toBeInTheDocument();
  expect(screen.getByText('请先查看失败详情，再发送后续消息重试。')).toBeInTheDocument();
});

it('says in Chinese that a repository too large to import fails again', async () => {
  card(turn('failed', { failureCause: 'repository_too_large' }));
  expect(
    await screen.findByText('发送后续消息仍会失败。请管理员提高仓库导入限制，或使用更小的仓库。'),
  ).toBeInTheDocument();
});

it('names a misconfigured site in Chinese', async () => {
  card(
    turn('failed', {
      failureCause: 'site_misconfigured',
      stateNote: 'Site misconfigured: the server that ran it cannot reach connected tools.',
    }),
  );
  const alert = await screen.findByRole('alert');
  expect(await screen.findByText('站点配置有误')).toBeInTheDocument();
  expect(alert).toHaveTextContent('The server that ran it cannot reach connected tools.');
});

it('says in Chinese that a chat it cannot reconnect goes on in a new one', async () => {
  card(turn('cancelled', { contextStatus: 'lost' }));
  expect(
    await screen.findByText(
      '无法重新连接此聊天。仍可查看对话和可用的工作区文件；若要继续，请开始新聊天。',
    ),
  ).toBeInTheDocument();
  expect(screen.getByRole('link', { name: '新聊天' })).toHaveAttribute('href', '/');
});
