// @vitest-environment jsdom
import { renderHook } from '@testing-library/react';
import { describe, expect, it, vi } from 'vitest';

import { displayJob } from '@/test/displayJob';
import type { AgentEvent, AgentHistoryTurn } from '../types';
import * as navigation from '../conversation/conversationTurnNavigation';
import type { JobDetailPanels } from './useJobDetailPanels';
import { useJobConversation } from './useJobConversation';

vi.mock('../conversation/conversationTurnNavigation', async (original) => {
  const actual = await original<typeof navigation>();
  return { ...actual, toNavigationEntry: vi.fn(actual.toNavigationEntry) };
});

const storedTurn = (at: number): AgentHistoryTurn => ({
  jobId: `turn_${at}`,
  turnNo: at,
  state: 'done',
  forkable: false,
  messages: [{ id: at, role: 'user', content: `Ask ${at}`, jobId: `turn_${at}` }],
  events: [],
});
const said = (id: number): AgentEvent =>
  ({ kind: 'message', text: `piece ${id}`, sourceEventId: id }) as AgentEvent;

describe('useJobConversation', () => {
  it('cuts the preview of the newest turn alone when one of its events arrives', () => {
    const historyTurns = Array.from({ length: 30 }, (_, index) => storedTurn(index + 1));
    const panels = {
      tab: 'chat',
      subagent: null,
      wideLayout: true,
      workspaceOpen: false,
      inspector: null,
    } as unknown as JobDetailPanels;
    const page = (events: AgentEvent[]) => ({
      job: displayJob({ id: 'live', turnNo: 31, state: 'running', historyTurns, events }),
      panels,
      attemptNo: 1,
      liveAttempt: 1,
      setAttemptNo: () => {},
      events: [],
      eventsLoading: false,
    });
    const { result, rerender } = renderHook(useJobConversation, { initialProps: page([said(1)]) });
    expect(result.current.navigationEntries).toHaveLength(31);
    vi.mocked(navigation.toNavigationEntry).mockClear();
    rerender(page([said(1), said(2)]));
    expect(navigation.toNavigationEntry).toHaveBeenCalledTimes(1);
  });
});
