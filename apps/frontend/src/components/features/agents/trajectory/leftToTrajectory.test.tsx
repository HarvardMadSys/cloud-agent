// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';

import { cleanup, render, screen } from '@testing-library/react';
import { afterEach, describe, expect, it } from 'vitest';

import type { AgentJobApi } from '@/lib/api/agents';
import type { AttemptLog } from '@/lib/api/agents/spans';
import { jobRow } from '@/test/agentJobs';
import { attemptLog, call, happened, text } from '@/test/trajectories';
import { InspectorHarness, stepsOf } from '@/test/trajectoryHarness';
import { turnRows } from '../adapt/turnRows';
import { EventList } from '../conversation/ChatMessages';
import type { StepTab } from './trajectoryInspectorTabs';
import { executionSteps } from './trajectoryStepText';

// Chat leaves out what a runtime writes for the model or about itself. Trajectory shows all of it:
// each is a listed step, whose details hold the text as recorded.

afterEach(cleanup);

const row = (fields: Partial<AgentJobApi>) =>
  jobRow({ id: 'ajob_1', turn_no: 1, current_attempt_id: 1, task_prompt: 'Test it', ...fields });

const listed = (attempt: AttemptLog, job: AgentJobApi) => executionSteps(stepsOf([attempt], [job]));

function inspect(attempt: AttemptLog, job: AgentJobApi, stepKey: string, tab: StepTab) {
  const selection = { kind: 'step', stepKey, tab } as const;
  render(<InspectorHarness attempts={[attempt]} jobs={[job]} selection={selection} />);
}

function expectNotInChat(attempt: AttemptLog, job: AgentJobApi, words: RegExp) {
  const { container, unmount } = render(
    <EventList events={turnRows([attempt], job)} jobId="ajob_1" presentation="detailed" />,
  );
  expect(container).not.toBeEmptyDOMElement();
  expect(container).not.toHaveTextContent(words);
  unmount();
}

describe('the message a stopped call left for the agent', () => {
  const NOTICE =
    "The user doesn't want to proceed with this tool use. STOP what you are doing and wait.";
  const stopped = call('Bash', { command: 'npm test' }, NOTICE, {
    state: 'stopped',
    facts: { status: 'cancelled' },
    data: { is_error: true },
  });

  it.each([
    [
      'the owner stopped',
      [stopped, happened('cancelled_by_owner')],
      { state: 'cancelled', cancel_requested: true },
    ],
    ['cancelled with an error result', [stopped], { state: 'failed', cancel_requested: false }],
  ] satisfies [string, Parameters<typeof attemptLog>[0], Partial<AgentJobApi>][])(
    'is in the result of a call %s',
    (_name, spans, fields) => {
      const [attempt, job] = [attemptLog(spans), row(fields)];
      expectNotInChat(attempt, job, /doesn't want to proceed/);
      const step = listed(attempt, job).find(({ kind }) => kind === 'tool')!;
      inspect(attempt, job, step.key, 'result');
      expect(screen.getByText(NOTICE)).toBeVisible();
    },
  );
});

describe('what a runtime says about itself', () => {
  const DIAGNOSTIC = '[ede_diagnostic] result_type=user last_content_type=n/a stop_reason=tool_use';

  it.each([
    ['beside the error that ended the run', `Reached maximum number of turns (8); ${DIAGNOSTIC}`],
    ['in a record of its own', DIAGNOSTIC],
  ])('is in the step of its record, %s', (_name, output) => {
    const attempt = attemptLog([
      text('Working on it.'),
      happened('error', { subtype: 'error_during_execution' }, { state: 'failed', output }),
    ]);
    const job = row({ state: 'failed' });
    expectNotInChat(attempt, job, /ede_diagnostic/);
    const step = listed(attempt, job).at(-1)!;
    expect(step).toMatchObject({ key: '1:2', stepNo: 3 });
    expect(step.detail).toContain(DIAGNOSTIC);
    inspect(attempt, job, step.key, 'summary');
    expect(screen.getByRole('group', { name: 'Text' })).toHaveTextContent(output);
  });
});
