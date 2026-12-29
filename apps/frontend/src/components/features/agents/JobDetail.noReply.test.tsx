// @vitest-environment jsdom
import { conversationOf, settledTurn } from '@/test/jobDetailPage';
import '@testing-library/jest-dom/vitest';

import { cleanup, render, screen, within } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it } from 'vitest';
import type { AgentJobApi } from '@/lib/api/agents';
import { call, happened, ownerMessage, text, turnLog, type Told } from '@/test/trajectories';
import { JobDetail } from './JobDetail';

const NO_REPLY = 'The agent finished without a reply.';

function rawJob(id: string, turn: number, overrides: Partial<AgentJobApi> = {}): AgentJobApi {
  return settledTurn(id, turn, {
    thread_id: 'no-reply-thread',
    title: 'No reply',
    runtime: 'kilo',
    ...overrides,
  });
}

const FINISHED = happened('result');
const ANSWER = text('hi');
const CALL = call('Bash', { command: 'echo hi' }, 'hi');

interface TurnShape {
  job?: Partial<AgentJobApi>;
  spans?: Told[];
  /** Whether its stored messages hold the answer. */
  answered?: boolean;
  /** A message the owner sent into the turn, which is stored, and in its log too if `logged`. */
  steer?: { text: string; logged: boolean };
}

function conversation(
  newest: TurnShape,
  earlier: TurnShape = { spans: [ANSWER, FINISHED], answered: true },
  openAt: 'earlier' | 'newest' = 'newest',
) {
  const shapes = [earlier, newest];
  const jobs = [rawJob('earlier-turn', 1, earlier.job), rawJob('newest-turn', 2, newest.job)];
  const attempts = shapes.map(({ steer, spans = [] }, index) =>
    turnLog(jobs[index], steer?.logged ? [ownerMessage(steer.text), ...spans] : spans),
  );
  const repliesTo = ({ steer, answered }: TurnShape) => [
    ...(steer ? [{ role: 'user' as const, content: steer.text, mid_turn: true }] : []),
    ...(answered ? [{ content: 'hi' }] : []),
  ];
  const page = conversationOf(jobs, attempts, {
    open: jobs[openAt === 'earlier' ? 0 : 1],
    replies: { 'earlier-turn': repliesTo(earlier), 'newest-turn': repliesTo(newest) },
  });
  return { ...page, userId: 'no-reply-owner' };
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
  it('says so where the newest turn’s reply would be (#1693)', () => {
    render(<JobDetail {...conversation({ spans: [FINISHED] })} />);
    const newest = turnRegion('Run 2');
    const notice = within(newest).getByText(NO_REPLY);
    expect(notice).toHaveClass('text-xs', 'text-secondary');
    const footer = document.querySelector('[data-block-key="newest-turn:footer"]')!;
    expect(notice.compareDocumentPosition(footer) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
    expect(within(newest).queryByText('Run failed')).not.toBeInTheDocument();
    expect(within(turnRegion('Run 1')).queryByText(new RegExp(NO_REPLY))).not.toBeInTheDocument();
  });

  it('says nothing when the newest turn answered, or only ran tools', () => {
    const { rerender } = render(
      <JobDetail {...conversation({ spans: [ANSWER, FINISHED], answered: true })} />,
    );
    expect(screen.queryByText(new RegExp(NO_REPLY))).not.toBeInTheDocument();
    rerender(<JobDetail {...conversation({ spans: [CALL, FINISHED] })} />);
    expect(screen.queryByText(new RegExp(NO_REPLY))).not.toBeInTheDocument();
  });

  it('says nothing for a turn the owner stopped, or whose answer is its pull request', () => {
    const { rerender } = render(
      <JobDetail
        {...conversation({ job: { state: 'cancelled', cancel_requested: true }, spans: [] })}
      />,
    );
    expect(within(turnRegion('Run 2')).getByText('Run stopped')).toBeInTheDocument();
    expect(screen.queryByText(new RegExp(NO_REPLY))).not.toBeInTheDocument();
    rerender(
      <JobDetail
        {...conversation({
          job: { published_pr_url: 'https://github.com/owner/repository/pull/7' },
          spans: [FINISHED],
        })}
      />,
    );
    expect(screen.queryByText(new RegExp(NO_REPLY))).not.toBeInTheDocument();
  });

  it('says so under an empty follow-up to a turn that opened a pull request', () => {
    const pr = 'https://github.com/owner/repository/pull/7';
    const props = conversation(
      { spans: [FINISHED] },
      { job: { published_pr_url: pr }, spans: [ANSWER, FINISHED], answered: true },
    );
    expect(props.job.prUrl).toBe(pr);
    render(<JobDetail {...props} />);
    expect(within(turnRegion('Run 2')).getByText(NO_REPLY)).toBeInTheDocument();
    expect(within(turnRegion('Run 1')).queryByText(new RegExp(NO_REPLY))).not.toBeInTheDocument();
  });

  it('says so when the only message in the newest turn is one the owner sent into it', () => {
    // Drawn from the log, or, when the log has none, from its stored copy (#1708).
    for (const logged of [true, false]) {
      render(
        <JobDetail {...conversation({ spans: [FINISHED], steer: { text: 'Hurry up', logged } })} />,
      );
      const newest = turnRegion('Run 2');
      expect(within(newest).getAllByText('Hurry up')).toHaveLength(1);
      expect(within(newest).getByText(NO_REPLY)).toBeInTheDocument();
      cleanup();
    }
  });

  it('says so when the newest turn’s only reply has no text', () => {
    render(<JobDetail {...conversation({ spans: [text(' \n'), FINISHED] })} />);
    expect(within(turnRegion('Run 2')).getByText(NO_REPLY)).toBeInTheDocument();
  });

  it('says so under an earlier turn, which a later one has answered', () => {
    render(
      <JobDetail
        {...conversation({ spans: [ANSWER, FINISHED], answered: true }, { spans: [FINISHED] })}
      />,
    );
    expect(within(turnRegion('Run 1')).getByText(NO_REPLY)).toBeInTheDocument();
    expect(within(turnRegion('Run 2')).queryByText(NO_REPLY)).not.toBeInTheDocument();
  });

  it('says it too where the turn can take no follow-up here', () => {
    const { rerender } = render(
      <JobDetail
        {...conversation(
          { spans: [ANSWER, FINISHED], answered: true },
          { spans: [FINISHED] },
          'earlier',
        )}
      />,
    );
    expect(within(turnRegion('Run 1')).getByText(NO_REPLY)).toBeInTheDocument();
    rerender(<JobDetail {...conversation({ job: { native_state: 'lost' }, spans: [FINISHED] })} />);
    expect(within(turnRegion('Run 2')).getByText(NO_REPLY)).toBeInTheDocument();
  });
});
