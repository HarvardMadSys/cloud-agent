// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';

import { cleanup, render, screen } from '@testing-library/react';
import { afterEach, describe, expect, it } from 'vitest';

import type { AgentThreadEventApi } from '@/lib/api/agents';
import { toDisplayEvent } from '../adapt/events';
import { ConversationMetricsProvider } from '../job-detail/conversationMetrics';
import { buildTrajectoryStepsWhole } from '../trajectory/trajectorySteps';
import type { AgentEvent, AgentJob, AgentThreadMessage } from '../types';
import { EventRow } from './ChatMessages';
import { ThreadTurn } from './ThreadTurn';

// A message sent into a running turn reads as the owner's bubble, marked with
// the step of the turn it arrived during, as the Trajectory numbers it.

afterEach(cleanup);

function stored(id: number, event_type: string, payload: Record<string, unknown>) {
  return {
    id,
    job_id: 'ajob_1',
    turn_no: 1,
    attempt_id: 1,
    seq: id,
    event_type,
    payload,
    created_at: null,
  } as AgentThreadEventApi;
}

const EVENTS = [
  stored(1, 'input', { text: 'Fix the build' }),
  stored(2, 'tool_use', { id: 't1', name: 'Bash', input: 'make' }),
  stored(3, 'tool_result', { tool_use_id: 't1', content: 'built' }),
  stored(4, 'tool_use', { id: 't2', name: 'Bash', input: 'make test' }),
  stored(5, 'user_message', { text: 'Also run the linter', pending_message_id: 'apmsg_1' }),
  stored(6, 'tool_result', { tool_use_id: 't2', content: 'passed' }),
];

const SETTLED = { state: 'done', conversationState: 'idle' } as AgentJob;

const steer = toDisplayEvent(EVENTS[4]) as AgentEvent;

describe('a message sent into a running turn', () => {
  it('is marked as a steer before the steps are counted, and outside a conversation page', () => {
    render(<EventRow event={steer} blockKey="ajob_1:event:5" />);

    expect(screen.getByText('Also run the linter')).toBeInTheDocument();
    expect(screen.getByText('Steer')).toHaveAttribute('title', 'Sent while the turn ran');
  });

  it("says which of the trajectory's steps it arrived during", () => {
    const steps = buildTrajectoryStepsWhole(EVENTS);
    render(
      <ConversationMetricsProvider
        job={SETTLED}
        jobs={[]}
        getSteps={() => steps}
        builtSteps={steps}
      >
        <EventRow event={steer} blockKey="ajob_1:event:5" />
      </ConversationMetricsProvider>,
    );

    // The prompt is step 1 and the two calls steps 2 and 3: the second call
    // was running when the turn took the message.
    const badge = screen.getByText('Steer · during step 3');
    expect(badge.closest('[data-block-key="ajob_1:event:5"]')).not.toBeNull();
    expect(steps.find((step) => step.anchorEventId === 5)).toMatchObject({
      stepNo: 4,
      steer: { duringStep: 3 },
    });
  });

  it('keeps the mark hidden on its line until the steps are counted, then shows it whole', async () => {
    const steps = buildTrajectoryStepsWhole(EVENTS);
    render(
      <ConversationMetricsProvider job={SETTLED} jobs={[]} getSteps={() => steps}>
        <EventRow event={steer} blockKey="ajob_1:event:5" />
      </ConversationMetricsProvider>,
    );

    // No "Steer" first and the number later: the mark appears once.
    const badge = document.querySelector('[data-steer-badge]')!;
    expect(badge).toHaveClass('invisible');
    expect(await screen.findByText('Steer · during step 3')).not.toHaveClass('invisible');
  });

  it('is marked as a steer from its stored copy, which does not say when it arrived', () => {
    const message: AgentThreadMessage = {
      id: 7,
      role: 'user',
      content: 'Also run the linter',
      jobId: 'ajob_1',
      createdAt: null,
      midTurn: true,
    };
    const { rerender } = render(<ThreadTurn message={message} />);
    expect(screen.getByText('Steer')).toBeInTheDocument();

    // The turn's prompt is no steer.
    rerender(<ThreadTurn message={{ ...message, midTurn: false }} />);
    expect(screen.queryByText('Steer')).not.toBeInTheDocument();
  });
});
