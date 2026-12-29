import { describe, expect, it } from 'vitest';
import { displayJob } from '@/test/displayJob';
import type { AgentEvent, AgentJob } from '../types';
import { terminalWorkspaceReady } from './terminalWorkspaceReady';

const preparing = (fields: { attemptNo?: number; endedAt?: string } = {}): AgentEvent => ({
  kind: 'lifecycle',
  text: 'workspace_preparing',
  attemptNo: 1,
  ...fields,
});
const PREPARED = preparing({ endedAt: '2026-12-29T10:00:05Z' });
const running = (events: AgentEvent[], fields: Partial<AgentJob> = {}) =>
  displayJob({ state: 'running', currentAttemptNo: 1, events, ...fields });

describe('the terminal of a turn', () => {
  it('can open once the workspace has been prepared', () => {
    expect(terminalWorkspaceReady(running([]))).toBe(false);
    expect(terminalWorkspaceReady(running([preparing()]))).toBe(false);
    expect(terminalWorkspaceReady(running([PREPARED, { kind: 'message', text: 'Hi.' }]))).toBe(
      true,
    );
  });

  it('waits for the workspace of the attempt that runs now', () => {
    expect(terminalWorkspaceReady(running([PREPARED], { currentAttemptNo: 2 }))).toBe(false);
    expect(terminalWorkspaceReady(running([PREPARED], { currentAttemptNo: undefined }))).toBe(
      false,
    );
  });

  it('can open whenever no turn runs, and not while one waits', () => {
    expect(terminalWorkspaceReady(displayJob())).toBe(true);
    expect(terminalWorkspaceReady(displayJob({ state: 'queued' }))).toBe(false);
  });
});
