// @vitest-environment jsdom
import { answerQueue } from '@/test/jobDetailPage';
import { displayJob } from '@/test/displayJob';
import { agentQuestion, jobUsage } from '@/test/responses';
import { TEST_CONNECTION } from '@/test/connectionConfig';
import '@/test/panelsLoaded';
import '@testing-library/jest-dom/vitest';

import { cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';

import { getAgentJobUsage, type AgentJobEventApi } from '@/lib/api/agents';
import { listThreadQuestions } from '@/lib/api/questions';
import { RUNNING_JOB } from '@/test/agentJobs';
import { toDisplayJob } from '@/components/features/agents/adapt/jobAdapter';
import { displayEvents } from '@/components/features/agents/adapt/transcriptFold';
import { AgentReadProvider } from '@/components/features/agents/AgentReadProvider';
import { transcriptPresentationDefaultKey } from '@/components/features/agents/conversation/transcriptPresentation';
import { JobDetail } from './JobDetail';
import { RowMark } from '@/test/rowMark';
import type { AgentJob } from '@/components/features/agents/types';

answerQueue('ajob_1', 'running');

function event(id: number, event_type: string, payload: Record<string, unknown>) {
  return { id, attempt_id: 1, seq: id, event_type, payload, created_at: null } as AgentJobEventApi;
}

/** A first turn that has its sandbox and has started answering. */
const ANSWERING = [
  event(1, 'lifecycle', { phase: 'started' }),
  event(2, 'lifecycle', { phase: 'workspace_ready' }),
  event(3, 'lifecycle', { phase: 'init' }),
  event(4, 'message', { text: 'Let me look at the tests.' }),
];

const RETRYING = [1, 2].map((attempt) =>
  event(4 + attempt, 'lifecycle', {
    phase: 'api_retry',
    attempt,
    max_retries: 15,
    retry_delay_ms: 2000,
    error_status: 529,
  }),
);

function running(log: AgentJobEventApi[]): AgentJob {
  return displayJob({
    title: 'Fix the flaky test',
    prompt: 'Fix the flaky test',
    state: 'running',
    events: displayEvents(log, RUNNING_JOB),
    liveNote: 'Waiting for LLM response',
  });
}

afterEach(() => {
  cleanup();
  localStorage.clear();
});

describe('the header’s status pill', () => {
  it('says that the run waits for an answer, as the sidebar does, and not that it runs a tool', async () => {
    const asking = { ...running(ANSWERING), liveNote: 'Running tool call' } as const;
    vi.mocked(listThreadQuestions).mockResolvedValueOnce({
      job_id: asking.id,
      attempt_id: 1,
      questions: [{ request_id: 'question-1', questions: [agentQuestion()] }],
    });
    render(
      <AgentReadProvider userId="alice">
        <JobDetail job={{ ...asking, currentAttemptId: 1 }} />
      </AgentReadProvider>,
    );
    const pill = screen.getByRole('group', { name: 'Run status' });
    expect(pill).toHaveTextContent(/^Running tool/);
    await waitFor(() => expect(pill).toHaveTextContent(/^Needs review/));
  });
});

describe("the agent's live status", () => {
  it('says Thinking… at the end of the transcript, after the last output', () => {
    render(<JobDetail job={running(ANSWERING)} />);

    const status = screen.getByRole('status', { name: 'Agent status' });
    expect(status).toHaveTextContent('Thinking…');
    const activity = screen.getByLabelText('Agent activity');
    expect(activity.lastElementChild).toContainElement(status);
    expect(
      within(activity).getByText('Let me look at the tests.').compareDocumentPosition(status) &
        Node.DOCUMENT_POSITION_FOLLOWING,
    ).toBeTruthy();
    expect(screen.queryByText('Waiting for LLM response')).not.toBeInTheDocument();
  });

  it('leaves the waiting to the retry row while the request is retried', () => {
    const { rerender } = render(<JobDetail job={running([...ANSWERING, ...RETRYING])} />);

    // The one live region is there for the next words, and says none.
    expect(screen.getByRole('status', { name: 'Agent status' })).toHaveTextContent(/^$/);
    expect(screen.getByText(/The model provider is busy\. Retrying \(2 of 15\)/)).toBeVisible();

    rerender(
      <JobDetail
        job={running([...ANSWERING, ...RETRYING, event(7, 'thinking', { text: 'Reading.' })])}
      />,
    );
    expect(screen.getByRole('status', { name: 'Agent status' })).toHaveTextContent('Thinking…');
    expect(screen.getByText('The model provider was busy. Retried 2 times.')).toBeVisible();
  });

  it('is said once in each view without a transcript: the list’s end, or above the composer', async () => {
    render(<JobDetail job={running(ANSWERING)} />);
    const composer = () => screen.getByLabelText('Add a follow-up').closest('[data-composer-dock]');

    fireEvent.click(screen.getByRole('button', { name: 'trajectory' }));
    const inList = await screen.findByRole('status', { name: 'Agent status' });
    expect(composer()).not.toContainElement(inList);
    expect(inList.closest('[data-live-row="own"]')).not.toBeNull();
    expect(screen.queryByLabelText('Agent activity')).not.toBeInTheDocument();

    fireEvent.click(screen.getByRole('button', { name: 'context' }));
    await waitFor(() =>
      expect(composer()).toContainElement(screen.getByRole('status', { name: 'Agent status' })),
    );
  });
});

describe('the end of a run', () => {
  // The agent's closing record arrives while the platform still saves the
  // workspace; only the turn's row says the run has ended.
  const ENDED = [
    ...ANSWERING,
    event(5, 'message', { text: 'The workspace has two files.' }),
    event(6, 'lifecycle', { phase: 'result' }),
  ];
  const row = {
    ...RUNNING_JOB,
    thread_id: 'ajob_1',
    repo: 'owner/repository',
    task_prompt: 'List the files in the workspace',
    model: 'qwen-test',
    model_connection_id: TEST_CONNECTION,
  };
  const page = (state: 'running' | 'succeeded') => (
    <>
      <RowMark job={{ ...toDisplayJob(row), conversationState: 'running', state: 'running' }} />
      <JobDetail
        job={toDisplayJob(
          { ...row, state, conversation_state: state === 'running' ? 'running' : 'idle' },
          { events: ENDED },
        )}
        userId="reader"
      />
    </>
  );

  it('says the run is finishing everywhere until its row says it ended, then done everywhere', () => {
    // Compact folds the rows once the run ends.
    localStorage.setItem(transcriptPresentationDefaultKey('reader'), 'standard');
    const { rerender } = render(page('running'));
    const pill = () => screen.getByRole('group', { name: 'Run status' });
    expect(pill()).toHaveTextContent(/^Finishing/);
    expect(screen.getByRole('status', { name: 'Agent status' })).toHaveTextContent('Finishing…');
    expect(screen.queryByText('Agent finished')).not.toBeInTheDocument();
    expect(screen.queryByText('In progress')).not.toBeInTheDocument();
    expect(screen.getByRole('button', { name: /^Stop/ })).toBeInTheDocument();
    expect(screen.getByRole('img', { name: 'Running' })).toBeInTheDocument();

    rerender(page('succeeded'));
    expect(pill()).toHaveTextContent(/^Done/);
    expect(screen.queryByText('Agent finished')).not.toBeInTheDocument();
    expect(screen.queryByRole('status', { name: 'Agent status' })).not.toBeInTheDocument();
    expect(screen.queryByRole('button', { name: /^Stop/ })).not.toBeInTheDocument();
    expect(screen.queryByRole('img', { name: 'Running' })).not.toBeInTheDocument();
    expect(screen.getByText('Done', { selector: '.sr-only' })).toBeInTheDocument();
  });

  it('keeps startup detail out of completed follow-ups and preserves their output', () => {
    localStorage.setItem(transcriptPresentationDefaultKey('reader'), 'standard');
    render(
      <JobDetail
        userId="reader"
        job={{
          ...running(ANSWERING),
          turnNo: 3,
          historyTurns: [
            {
              jobId: 'ajob_2',
              turnNo: 2,
              state: 'done',
              forkable: true,
              messages: [],
              events: [
                { kind: 'lifecycle', text: 'workspace_preparing', attemptNo: 1 },
                { kind: 'lifecycle', text: 'workspace_reused', attemptNo: 1 },
                { kind: 'message', text: 'Follow-up answer', attemptNo: 1 },
                { kind: 'lifecycle', text: 'result', attemptNo: 1 },
              ],
            },
          ],
        }}
      />,
    );
    const history = within(screen.getByLabelText('Run 2 agent activity'));
    expect(history.queryByText(/workspace/i)).not.toBeInTheDocument();
    expect(history.getByText('Follow-up answer')).toBeInTheDocument();
    expect(history.queryByText('Agent finished')).not.toBeInTheDocument();
  });

  it('keeps a successful reply free of completion metadata, which only the pill gives', () => {
    const stateNote = 'agent completed (shared workspace; publication snapshot pending)';
    const job = {
      ...running(ANSWERING),
      liveNote: undefined,
      stateNote,
    };
    render(<JobDetail job={{ ...job, state: 'needs_review', conversationState: 'idle' }} />);
    expect(screen.queryByText(stateNote)).not.toBeInTheDocument();
    const transcript = screen.getByRole('region', { name: 'Task progress' });
    expect(
      within(transcript).queryByText(/^(Done|Completed|Outcome|Needs review)$/),
    ).not.toBeInTheDocument();
    expect(screen.getByRole('group', { name: 'Run status' })).toHaveTextContent(/^Done/);
    expect(screen.queryByRole('dialog', { name: 'Run details' })).not.toBeInTheDocument();
    expect(screen.queryByText('Sandbox')).not.toBeInTheDocument();
  });
});

describe('a running turn’s usage line', () => {
  it('sits below the turn while it runs, and under its newest reply once it settles', async () => {
    // A provided model's note is what Chat shows of the usage; the tokens are
    // in the Context tab.
    vi.mocked(getAgentJobUsage)
      .mockClear()
      .mockResolvedValue(
        jobUsage({ input_tokens: 1200, output_tokens: 80 }, { source: 'provided' }),
      );
    const { rerender } = render(<JobDetail job={running(ANSWERING)} />);
    const usage = await screen.findByRole('region', { name: 'Usage' });
    expect(usage).toHaveTextContent(/a model this deployment provides/);
    expect(screen.queryByText(/output tokens/)).not.toBeInTheDocument();
    // Usage changes while the turn runs, so it sits below the footer, not above rows still being
    // added.
    const reply = (text: string) => screen.getByText(text).closest<HTMLElement>('.group')!;
    const inReply = (text: string) => within(reply(text)).queryByRole('region', { name: 'Usage' });
    expect(inReply('Let me look at the tests.')).toBeNull();
    const footer = document.querySelector('[data-block-key="ajob_1:footer"]')!;
    expect(footer.compareDocumentPosition(usage) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();

    const answered = [...ANSWERING, event(5, 'message', { text: 'The fix is ready.' })];
    rerender(<JobDetail job={running(answered)} />);
    expect(inReply('The fix is ready.')).toBeNull();
    expect(screen.getAllByRole('region', { name: 'Usage' })).toHaveLength(1);
    expect(getAgentJobUsage).toHaveBeenCalledTimes(1);

    const settled = { ...running(answered), liveNote: undefined };
    rerender(<JobDetail job={{ ...settled, state: 'done', conversationState: 'idle' }} />);
    await waitFor(() => expect(inReply('The fix is ready.')).toBeInTheDocument());
    expect(inReply('Let me look at the tests.')).toBeNull();
    expect(screen.getAllByRole('region', { name: 'Usage' })).toHaveLength(1);
    expect(screen.queryByText(/output tokens/)).not.toBeInTheDocument();
    vi.mocked(getAgentJobUsage).mockResolvedValue(null);
  });
});
