// @vitest-environment jsdom
import { answerQueue, did } from '@/test/jobDetailPage';
import { text } from '@/test/trajectories';
import { displayJob } from '@/test/displayJob';
import '@testing-library/jest-dom/vitest';

import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, beforeAll, beforeEach, describe, expect, it, vi } from 'vitest';

import { LocaleProvider } from '@/components/providers/LocaleProvider';
import { LOCALE_STORAGE_KEY } from '@/lib/i18n/locales';
import { submitThreadMessage } from '@/lib/api/pendingMessages';
import { loadDictionary } from '@/lib/i18n/translate';
import { APIError } from '@/lib/utils/errors';
import { JobDetail } from './JobDetail';

answerQueue('job-a', 'succeeded', { mid_turn_input_supported: true });

const JOB = displayJob({ id: 'job-a', threadId: 'thread-a', title: 'Task thread-a' });

beforeAll(async () => {
  await loadDictionary('zh-CN');
});

beforeEach(() => {
  localStorage.setItem(LOCALE_STORAGE_KEY, 'zh-CN');
});

afterEach(() => {
  cleanup();
  localStorage.clear();
});

describe('the chat in Chinese', () => {
  it('names the conversation and the agent’s activity in it', async () => {
    render(
      <LocaleProvider>
        <JobDetail {...did(JOB, [text('Two tests pass.')])} />
      </LocaleProvider>,
    );

    expect(await screen.findByRole('region', { name: '任务进度' })).toBeInTheDocument();
    expect(screen.getByLabelText('Agent 活动')).toBeInTheDocument();
  });

  it('names each run and what its agent did, for a screen reader', async () => {
    const earlier = {
      jobId: 'job-0',
      turnNo: 1,
      state: 'done' as const,
      forkable: false,
      messages: [],
      events: [{ kind: 'message' as const, text: 'Done.', attemptNo: 1 }],
    };
    render(
      <LocaleProvider>
        <JobDetail job={{ ...JOB, turnNo: 2, historyTurns: [earlier] }} />
      </LocaleProvider>,
    );

    expect(await screen.findByRole('region', { name: '第 1 次运行' })).toBeInTheDocument();
    expect(screen.getByRole('region', { name: '第 2 次运行' })).toBeInTheDocument();
    expect(screen.getByLabelText('第 1 次运行的 Agent 活动')).toHaveTextContent('Done.');
  });
});

describe('a failed request in Chinese', () => {
  // The API's error carries no words of its own here.
  it('says the message was not sent', async () => {
    vi.mocked(submitThreadMessage).mockRejectedValueOnce(
      new APIError('conversation_busy', '', 409),
    );
    render(
      <LocaleProvider>
        <JobDetail {...did(JOB, [text('Two tests pass.')])} />
      </LocaleProvider>,
    );
    const box = await screen.findByLabelText('添加后续消息');
    fireEvent.change(box, { target: { value: 'Run the tests again' } });
    await waitFor(() => expect(screen.getByRole('button', { name: '发送' })).toBeEnabled());
    fireEvent.keyDown(box, { key: 'Enter' });

    expect(await screen.findByText('无法发送这条消息。')).toBeInTheDocument();
  });
});

describe('an idle or lost task in Chinese', () => {
  it('says a sandbox stopped for inactivity wakes with the next message', async () => {
    render(
      <LocaleProvider>
        <JobDetail
          job={{ ...JOB, sandboxId: 'asbx_a', nativeState: 'ready', residentState: 'stopped' }}
        />
      </LocaleProvider>,
    );

    expect(await screen.findByText('发送后会重启沙箱，文件都还在。')).toBeInTheDocument();
    expect(screen.getByLabelText('添加后续消息')).toBeEnabled();
  });

  it('says the sandbox was lost and offers a new task in place of the box', async () => {
    render(
      <LocaleProvider>
        <JobDetail
          job={{ ...JOB, sandboxId: 'asbx_a', contextStatus: 'live', nativeState: 'lost' }}
        />
      </LocaleProvider>,
    );

    expect(
      await screen.findByText(
        '此任务的沙箱已被删除，或随其所在的服务器一起丢失，因此此任务无法继续。',
      ),
    ).toBeInTheDocument();
    expect(screen.queryByLabelText('添加后续消息')).toBeNull();
    expect(
      screen.getByText(
        '此任务无法再接收消息。新任务会沿用它的仓库、Agent 和模型，但不包括这段对话和尚未推送的更改。',
      ),
    ).toBeInTheDocument();
    expect(screen.getByRole('link', { name: '在新任务中继续' })).toHaveAttribute(
      'href',
      '/?repo=owner%2Frepository',
    );
  });
});
