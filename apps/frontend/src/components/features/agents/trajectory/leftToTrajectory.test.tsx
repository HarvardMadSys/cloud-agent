// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';

import { cleanup, render, screen } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';

import type { AgentJobApi } from '@/lib/api/agents';
import { jobRow } from '@/test/agentJobs';
import { call, event } from '@/test/storedEvents';
import { displayEvents } from '../adapt/transcriptFold';
import { EventList } from '../conversation/ChatMessages';
import { TrajectoryInspector } from './TrajectoryInspector';
import type { StepTab } from './trajectoryInspectorTabs';
import { buildTrajectorySteps, type StoredEvent } from './trajectorySteps';
import { executionSteps } from './trajectoryStepText';
import type { AgentJob } from '../types';

// Chat leaves out what a runtime writes for the model or about itself. Trajectory shows all of it:
// each is a listed step, whose details hold the text as recorded.

vi.mock('@/lib/api/agents', () => ({
  getAgentAttemptTelemetry: vi.fn(async () => ({ attempt_id: 1, resources: null })),
  getAgentJobUsage: vi.fn(),
}));

afterEach(cleanup);

const listed = (events: StoredEvent[]) => executionSteps(buildTrajectorySteps(events));

function inspect(events: StoredEvent[], stepKey: string, tab: StepTab) {
  const job = { id: 'ajob_1', runtime: 'claude-code', turnNo: 1 } as AgentJob;
  render(
    <TrajectoryInspector
      selection={{ kind: 'step', stepKey, tab }}
      steps={buildTrajectorySteps(events)}
      events={events}
      jobs={[]}
      currentJob={job}
      query=""
      filter={null}
      onClearQuery={vi.fn()}
      onClearFilter={vi.fn()}
      onSelectTab={vi.fn()}
      onSelectStep={vi.fn()}
      onClose={vi.fn()}
      onOpenGitDiff={vi.fn()}
    />,
  );
}

function expectNotInChat(events: StoredEvent[], job: Partial<AgentJobApi>, text: RegExp) {
  const rows = displayEvents(events, jobRow({ id: 'ajob_1', current_attempt_id: 1, ...job }));
  const { container, unmount } = render(
    <EventList events={rows} jobId="ajob_1" presentation="detailed" />,
  );
  expect(container).not.toHaveTextContent(text);
  unmount();
}

describe('the message a stopped call left for the agent', () => {
  const NOTICE =
    "The user doesn't want to proceed with this tool use. STOP what you are doing and wait.";
  const [use, result] = call(1, 'Bash', { command: 'npm test' }, { content: NOTICE });
  const stopped = [
    use,
    { ...result, payload: { ...result.payload, is_error: true, native_tool_status: 'cancelled' } },
  ];
  const byOwner = event({
    id: 9,
    event_type: 'lifecycle',
    payload: { phase: 'cancelled_by_owner' },
  });

  it.each([
    ['the owner stopped', [...stopped, byOwner], { state: 'cancelled', cancel_requested: true }],
    ['cancelled with an error result', stopped, { state: 'failed', cancel_requested: false }],
  ] satisfies [string, StoredEvent[], Partial<AgentJobApi>][])(
    'is in the result of a call %s',
    (_name, events, job) => {
      expectNotInChat(events, job, /doesn't want to proceed/);
      const step = listed(events).find(({ kind }) => kind === 'tool')!;
      expect(step.result?.text).toBe(NOTICE);
      inspect(events, step.key, 'result');
      expect(screen.getByText(NOTICE)).toBeVisible();
    },
  );
});

describe('what a runtime says about itself', () => {
  const DIAGNOSTIC = '[ede_diagnostic] result_type=user last_content_type=n/a stop_reason=tool_use';

  it.each([
    ['beside the error that ended the run', `Reached maximum number of turns (8); ${DIAGNOSTIC}`],
    ['in a record of its own', DIAGNOSTIC],
  ])('is in the step of its record, %s', (_name, text) => {
    const events = [
      event({ id: 1, payload: { text: 'Working on it.' } }),
      event({ id: 2, event_type: 'error', payload: { subtype: 'error_during_execution', text } }),
    ];
    expectNotInChat(events, { state: 'failed' }, /ede_diagnostic/);
    const step = listed(events).at(-1)!;
    expect(step.anchorEventId).toBe(2);
    expect(step.stepNo).toBe(2);
    expect(step.detail).toContain(DIAGNOSTIC);
    inspect(events, step.key, 'summary');
    expect(document.body).toHaveTextContent(text);
  });
});
