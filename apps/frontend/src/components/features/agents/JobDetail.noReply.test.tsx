// @vitest-environment jsdom
import { settledTurn } from '@/test/jobDetailPage';
import '@testing-library/jest-dom/vitest';

import { cleanup, render, screen, within } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it } from 'vitest';
import { type AgentJobApi, type AgentThreadApi, type AgentThreadEventApi } from '@/lib/api/agents';
import { toDisplayJob } from './adapt/jobAdapter';
import { JobDetail } from './JobDetail';
import { threadFields } from '@/test/agentJobs';

const NO_REPLY = 'The agent finished without a reply.';
const TRY_AGAIN = 'Send a follow-up to try again.';

function rawJob(id: string, turn: number, overrides: Partial<AgentJobApi> = {}): AgentJobApi {
  return settledTurn(id, turn, {
    thread_id: 'no-reply-thread',
    title: 'No reply',
    runtime: 'kilo',
    ...overrides,
  });
}

type Recorded = Pick<AgentThreadEventApi, 'event_type' | 'payload'>;

/** What a turn's log records, in order, as the page reads it. */
function logOf(job: AgentJobApi, records: Recorded[]): AgentThreadEventApi[] {
  return records.map((record, index) => ({
    id: job.turn_no! * 100 + index + 1,
    job_id: job.id,
    turn_no: job.turn_no!,
    attempt_id: job.current_attempt_id!,
    seq: index + 1,
    created_at: null,
    ...record,
  }));
}

const FINISHED: Recorded = { event_type: 'lifecycle', payload: { phase: 'result' } };
const ANSWER: Recorded = { event_type: 'message', payload: { text: 'hi' } };
const CALL: Recorded = {
  event_type: 'tool_use',
  payload: { id: 'call-1', name: 'Bash', input: { command: 'echo hi' } },
};

interface TurnShape {
  job?: Partial<AgentJobApi>;
  records?: Recorded[];
  /** Whether the durable copy holds an answer. */
  answered?: boolean;
  /** A message the owner sent into the turn: its stored copy, and its row if logged. */
  steer?: { text: string; logged: boolean };
}

function conversation(
  newest: TurnShape,
  earlier: TurnShape = { records: [ANSWER, FINISHED], answered: true },
  openAt: 'earlier' | 'newest' = 'newest',
) {
  const shapes = [earlier, newest];
  const jobs = [rawJob('earlier-turn', 1, earlier.job), rawJob('newest-turn', 2, newest.job)];
  const events = jobs.flatMap((job, index) => {
    const steer = shapes[index].steer;
    const logged: Recorded[] = steer?.logged
      ? [{ event_type: 'user_message', payload: { text: steer.text } }]
      : [];
    return logOf(job, [...logged, ...(shapes[index].records ?? [])]);
  });
  const thread: AgentThreadApi = {
    ...threadFields('no-reply-thread'),
    jobs,
    messages: jobs.flatMap((job, index) => {
      const question = {
        id: job.turn_no! * 10,
        role: 'user' as const,
        content: job.task_prompt,
        job_id: job.id,
        created_at: null,
      };
      const steer = shapes[index].steer;
      const asked = steer
        ? [question, { ...question, id: question.id + 2, content: steer.text, mid_turn: true }]
        : [question];
      if (!shapes[index].answered) return asked;
      return [
        ...asked,
        { ...question, id: question.id + 1, role: 'assistant' as const, content: 'hi' },
      ];
    }),
  };
  const current = openAt === 'earlier' ? jobs[0] : jobs[1];
  const own = events.filter((event) => event.job_id === current.id);
  return {
    job: toDisplayJob(current, { events: own, thread, threadEvents: events }),
    events,
    threadJobs: jobs,
    userId: 'no-reply-owner',
  };
}

function turnRegion(name: 'Run 1' | 'Run 2'): HTMLElement {
  return screen.getByRole('region', { name });
}

beforeEach(() => {
  localStorage.clear();
  sessionStorage.clear();
});

afterEach(cleanup);

describe('a turn that completed without a reply', () => {
  it('says so where the newest turn’s reply would be, and how to try again (#1693)', () => {
    render(<JobDetail {...conversation({ records: [FINISHED] })} />);
    const newest = turnRegion('Run 2');
    const notice = within(newest).getByText(`${NO_REPLY} ${TRY_AGAIN}`);
    expect(notice).toHaveClass('text-xs', 'text-secondary');
    const footer = document.querySelector('[data-block-key="newest-turn:footer"]')!;
    expect(notice.compareDocumentPosition(footer) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
    expect(within(newest).queryByText('Run failed')).not.toBeInTheDocument();
    expect(within(turnRegion('Run 1')).queryByText(new RegExp(NO_REPLY))).not.toBeInTheDocument();
  });

  it('says nothing when the newest turn answered, or only ran tools', () => {
    const { rerender } = render(
      <JobDetail {...conversation({ records: [ANSWER, FINISHED], answered: true })} />,
    );
    expect(screen.queryByText(new RegExp(NO_REPLY))).not.toBeInTheDocument();
    rerender(<JobDetail {...conversation({ records: [CALL, FINISHED] })} />);
    expect(screen.queryByText(new RegExp(NO_REPLY))).not.toBeInTheDocument();
  });

  it('says nothing for a turn the owner stopped, or whose answer is its pull request', () => {
    const { rerender } = render(
      <JobDetail
        {...conversation({ job: { state: 'cancelled', cancel_requested: true }, records: [] })}
      />,
    );
    expect(within(turnRegion('Run 2')).getByText('Run stopped')).toBeInTheDocument();
    expect(screen.queryByText(new RegExp(NO_REPLY))).not.toBeInTheDocument();
    rerender(
      <JobDetail
        {...conversation({
          job: { published_pr_url: 'https://github.com/owner/repository/pull/7' },
          records: [FINISHED],
        })}
      />,
    );
    expect(screen.queryByText(new RegExp(NO_REPLY))).not.toBeInTheDocument();
  });

  it('says so under an empty follow-up to a turn that opened a pull request', () => {
    const pr = 'https://github.com/owner/repository/pull/7';
    const props = conversation(
      { records: [FINISHED] },
      { job: { published_pr_url: pr }, records: [ANSWER, FINISHED], answered: true },
    );
    expect(props.job.prUrl).toBe(pr);
    render(<JobDetail {...props} />);
    expect(within(turnRegion('Run 2')).getByText(`${NO_REPLY} ${TRY_AGAIN}`)).toBeInTheDocument();
    expect(within(turnRegion('Run 1')).queryByText(new RegExp(NO_REPLY))).not.toBeInTheDocument();
  });

  it('says so when the only message in the newest turn is one the owner sent into it', () => {
    // Drawn from its row in the log, or, when the log has none, its stored copy (#1708).
    for (const logged of [true, false]) {
      render(
        <JobDetail
          {...conversation({ records: [FINISHED], steer: { text: 'Hurry up', logged } })}
        />,
      );
      const newest = turnRegion('Run 2');
      expect(within(newest).getAllByText('Hurry up')).toHaveLength(1);
      expect(within(newest).getByText(`${NO_REPLY} ${TRY_AGAIN}`)).toBeInTheDocument();
      cleanup();
    }
  });

  it('says so when the newest turn’s only reply has no text', () => {
    const blank: Recorded = { event_type: 'message', payload: { text: ' \n' } };
    render(<JobDetail {...conversation({ records: [blank, FINISHED] })} />);
    expect(within(turnRegion('Run 2')).getByText(`${NO_REPLY} ${TRY_AGAIN}`)).toBeInTheDocument();
  });

  it('says only what happened under an earlier turn, which a later one has answered', () => {
    render(
      <JobDetail
        {...conversation({ records: [ANSWER, FINISHED], answered: true }, { records: [FINISHED] })}
      />,
    );
    expect(within(turnRegion('Run 1')).getByText(NO_REPLY)).toBeInTheDocument();
    expect(screen.queryByText(new RegExp(TRY_AGAIN))).not.toBeInTheDocument();
    expect(within(turnRegion('Run 2')).queryByText(NO_REPLY)).not.toBeInTheDocument();
  });

  it('does not say to try again where the turn can take no follow-up here', () => {
    const { rerender } = render(
      <JobDetail
        {...conversation(
          { records: [ANSWER, FINISHED], answered: true },
          { records: [FINISHED] },
          'earlier',
        )}
      />,
    );
    expect(within(turnRegion('Run 1')).getByText(NO_REPLY)).toBeInTheDocument();
    expect(screen.queryByText(new RegExp(TRY_AGAIN))).not.toBeInTheDocument();
    rerender(
      <JobDetail {...conversation({ job: { native_state: 'lost' }, records: [FINISHED] })} />,
    );
    expect(within(turnRegion('Run 2')).getByText(NO_REPLY)).toBeInTheDocument();
    expect(screen.queryByText(new RegExp(TRY_AGAIN))).not.toBeInTheDocument();
  });
});
