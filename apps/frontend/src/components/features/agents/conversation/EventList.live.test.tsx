// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';

import { cleanup, render, screen } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { displayJob } from '@/test/displayJob';
import type { AgentEvent, AgentJob, ToolUseEvent } from '../types';
import { EventList } from './ChatMessages';
import { RowDisclosureProvider } from './steps/rowDisclosure';
import type { TranscriptPresentation } from './transcriptPresentation';

const jobId = 'ajob_1';

function call(id: number, change: Partial<ToolUseEvent> = {}): ToolUseEvent {
  return {
    kind: 'tool_use',
    tool: 'Bash',
    id: `call_${id}`,
    detail: `step ${id}`,
    input: { command: `step ${id}`, description: `Do step ${id}` },
    output: ['done'],
    resultState: 'received',
    attemptNo: 1,
    sourceEventId: id,
    ...change,
  };
}

const waiting = (id: number, change: Partial<ToolUseEvent> = {}) =>
  call(id, { output: undefined, resultState: 'waiting', at: '2026-12-22T10:00:00Z', ...change });

const said = (id: number, text: string): AgentEvent => ({
  kind: 'message',
  text,
  attemptNo: 1,
  sourceEventId: id,
});
function thinking(change: Partial<AgentJob> = {}): AgentJob {
  return displayJob({
    id: jobId,
    state: 'running',
    liveNote: 'Waiting for LLM response',
    liveNoteStartedAt: '2026-12-22T10:00:00Z',
    ...change,
  });
}

const calling = (event: ToolUseEvent) =>
  thinking({ liveNote: 'Running tool call', liveTool: { call: event } });

function view(events: AgentEvent[], job: AgentJob, presentation: TranscriptPresentation) {
  return (
    <RowDisclosureProvider>
      <EventList {...{ events, jobId, presentation }} live running={{ job }} />
    </RowDisclosureProvider>
  );
}

const regions = () => screen.queryAllByRole('status', { name: 'Agent status' });

beforeEach(() => {
  vi.useFakeTimers();
  vi.setSystemTime('2026-12-22T10:00:12Z');
});
afterEach(() => {
  cleanup();
  vi.useRealTimers();
});

describe('what the running agent does, read out', () => {
  it.each(['compact', 'standard', 'detailed'] as const)(
    'comes from one region that stays, whatever shows the words (%s)',
    (level) => {
      const before = [said(1, 'Now the tests.')];
      const { rerender } = render(view(before, thinking(), level));
      const [region] = regions();
      expect(region).toHaveTextContent('Thinking…');

      rerender(view([...before, waiting(2)], calling(waiting(2)), level));
      expect(regions()).toEqual([region]);
      expect(region).toHaveTextContent('Running step 2');

      const retry: AgentEvent = { kind: 'model_retry', attempt: 1, attemptNo: 1, sourceEventId: 3 };
      rerender(view([...before, call(2), retry], thinking(), level));
      expect(regions()).toEqual([region]);
      // The row of the retried request says what the run waits for.
      expect(region).toHaveTextContent(/^$/);

      rerender(view([...before, call(2)], thinking(), level));
      expect(regions()).toEqual([region]);
      expect(region).toHaveTextContent('Thinking…');
    },
  );
});
