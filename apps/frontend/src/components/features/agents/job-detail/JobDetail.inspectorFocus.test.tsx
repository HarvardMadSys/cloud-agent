// @vitest-environment jsdom
import { answerQueue } from '@/test/jobDetailPage';
import { trajectoryLink } from '@/test/chatSteps';
import { displayJob } from '@/test/displayJob';
import '@/test/panelsLoaded';
import '@testing-library/jest-dom/vitest';

import { cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { afterEach, beforeAll, beforeEach, describe, expect, it } from 'vitest';

import { LocaleProvider } from '@/components/providers/LocaleProvider';
import { storedOnClock } from '@/test/storedEvents';
import { LOCALE_STORAGE_KEY } from '@/lib/i18n/locales';
import { loadDictionary } from '@/lib/i18n/translate';
import { transcriptPresentationDefaultKey } from '@/components/features/agents/conversation/transcriptPresentation';
import { JobDetail } from './JobDetail';
import type { AgentJob } from '@/components/features/agents/types';

answerQueue('job-a', 'succeeded', { mid_turn_input_supported: true });

const JOB = displayJob({
  id: 'job-a',
  threadId: 'thread-a',
  title: 'Task thread-a',
});

const stored = (id: number, type: string, payload: Record<string, unknown>) =>
  storedOnClock(id, type, payload, { job_id: 'job-a' });

/** One assistant message and the call it made: the turn's steps 2 and 3. */
const EVENTS = [
  stored(1, 'message', { text: 'Running the tests.', usage_id: 'msg_1' }),
  stored(2, 'tool_use', {
    id: 't1',
    name: 'Bash',
    input: { command: 'pytest -q' },
    usage_id: 'msg_1',
  }),
  stored(3, 'tool_result', { tool_use_id: 't1', content: '2 passed' }),
];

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

async function openCallDetails() {
  render(
    <LocaleProvider>
      <JobDetail job={JOB} events={EVENTS} threadJobs={[]} />
    </LocaleProvider>,
  );
  fireEvent.click(await screen.findByRole('button', { name: '轨迹' }));
  fireEvent.click(await screen.findByText('Bash'));
  const inspector = document.getElementById('job-inspector-pane')!;
  const close = await within(inspector).findByRole('button', { name: '关闭详情' });
  await waitFor(() => expect(close).toHaveFocus());
  return { inspector, close };
}

describe('the step details in Chinese', () => {
  it('take focus when the reader picks another step in the list', async () => {
    const { inspector, close } = await openCallDetails();
    const message = within(screen.getByRole('region', { name: '轨迹' })).getByRole('button', {
      name: /Running the tests/,
    });
    message.focus();
    fireEvent.click(message);

    expect(inspector).toHaveTextContent('Running the tests.');
    expect(close).toHaveFocus();
  });

  it('take focus when the link the reader followed inside them goes away', async () => {
    const { inspector, close } = await openCallDetails();
    const link = within(inspector).getByRole('button', { name: '助手消息 ›' });
    link.focus();
    fireEvent.click(link);

    expect(link).not.toBeInTheDocument();
    expect(inspector).toHaveTextContent('Running the tests.');
    expect(close).toHaveFocus();
  });

  it('keep focus when the reader clears the search that hid their step', async () => {
    const { inspector, close } = await openCallDetails();
    // Only the message says "Running", so the search hides the Bash call.
    fireEvent.change(screen.getByRole('searchbox', { name: '搜索步骤' }), {
      target: { value: 'Running' },
    });
    const clear = within(inspector).getByRole('button', { name: '清除搜索' });
    clear.focus();
    fireEvent.click(clear);

    expect(clear).not.toBeInTheDocument();
    expect(screen.getByRole('searchbox', { name: '搜索步骤' })).toHaveValue('');
    expect(close).toHaveFocus();
  });
});

describe('a step in Chat', () => {
  it('opens the call’s own step, not the message that made it', async () => {
    const job: AgentJob = {
      ...JOB,
      events: [
        { kind: 'message', text: 'Running the tests.', attemptNo: 1, sourceEventId: 1 },
        {
          kind: 'tool_use',
          tool: 'Bash',
          id: 't1',
          detail: 'pytest -q',
          input: { command: 'pytest -q' },
          output: ['2 passed'],
          resultState: 'received',
          attemptNo: 1,
          sourceEventId: 2,
        },
      ],
    };
    // Compact folds a finished run's calls.
    localStorage.setItem(transcriptPresentationDefaultKey('reader'), 'standard');
    render(
      <LocaleProvider>
        <JobDetail job={job} events={EVENTS} threadJobs={[]} userId="reader" />
      </LocaleProvider>,
    );
    await screen.findByRole('button', { name: /pytest -q/ });
    fireEvent.click(trajectoryLink('运行 pytest -q'));

    const inspector = document.getElementById('job-inspector-pane')!;
    expect(
      await within(inspector).findByRole('button', { name: '助手消息 ›' }),
    ).toBeInTheDocument();
    expect(inspector).not.toHaveTextContent('Running the tests.');
  });
});
