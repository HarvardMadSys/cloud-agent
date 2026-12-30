// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';

import { cleanup, render, screen } from '@testing-library/react';
import { afterEach, describe, expect, it } from 'vitest';

import { NO_TRAJECTORY, withRead } from '@/lib/trajectory/trajectory';
import { RUNNING_JOB } from '@/test/agentJobs';
import { attemptLog, call, ownerMessage } from '@/test/trajectories';
import { turnRows } from '../adapt/turnRows';
import { ConversationMetricsProvider } from '../job-detail/conversationMetrics';
import { createStepsReader } from '../trajectory/trajectorySteps';
import type { AgentThreadMessage } from '../types';
import { EventRow } from './ChatMessages';
import { ThreadTurn } from './ThreadTurn';

afterEach(cleanup);

const LOG = attemptLog([
  call('Bash', { command: 'make' }, 'built'),
  call('Bash', { command: 'make test' }, 'passed'),
  ownerMessage('Also run the linter'),
]);
const [, , steer] = turnRows([LOG]);

describe('a message sent into a running turn', () => {
  it('is marked as a steer outside a conversation page', () => {
    render(<EventRow event={steer} blockKey="ajob_1:e1:3" />);

    expect(screen.getByText('Also run the linter')).toBeInTheDocument();
    expect(screen.getByText('Steer')).toHaveAttribute('title', 'Sent while the turn ran');
  });

  it("says which of the trajectory's steps it arrived during", () => {
    const steps = createStepsReader()(withRead(NO_TRAJECTORY, [LOG]), [RUNNING_JOB]);
    render(
      <ConversationMetricsProvider jobs={[]} trajectory={NO_TRAJECTORY} getSteps={() => steps}>
        <EventRow event={steer} blockKey="ajob_1:e1:3" />
      </ConversationMetricsProvider>,
    );

    // The prompt is step 1 and the two calls steps 2 and 3.
    const badge = screen.getByText('Steer · Trajectory step 3');
    expect(badge).toHaveAttribute(
      'title',
      'Sent while the turn ran. It arrived during step 3 of the turn’s trajectory.',
    );
    expect(badge.closest('[data-block-key="ajob_1:e1:3"]')).not.toBeNull();
  });

  it('is marked as a steer from its stored copy, which does not say when it arrived', () => {
    const message: AgentThreadMessage = {
      id: 7,
      role: 'user',
      content: 'Also run the linter',
      jobId: 'ajob_1',
      midTurn: true,
    };
    const { rerender } = render(<ThreadTurn message={message} />);
    expect(screen.getByText('Steer')).toBeInTheDocument();

    // The turn's prompt is no steer.
    rerender(<ThreadTurn message={{ ...message, midTurn: false }} />);
    expect(screen.queryByText('Steer')).not.toBeInTheDocument();
  });
});
