import { describe, expect, it } from 'vitest';

import type { ConversationTurnNavigationEntry } from '../conversation/conversationTurnNavigation';
import { showsTurnRail } from './TranscriptOverlays';

type RailInputs = Parameters<typeof showsTurnRail>[0];

const TWO_TURNS = [{}, {}] as ConversationTurnNavigationEntry[];

function inputs(
  overrides: Partial<Omit<RailInputs, 'scroll'>> = {},
  viewport: Partial<RailInputs['scroll']['viewport']> = {},
): RailInputs {
  return {
    tab: 'chat',
    showingSubagent: false,
    activityVisible: false,
    navigationEntries: TWO_TURNS,
    scroll: { viewport: { width: 720, readingHeight: 200, finePointer: true, ...viewport } },
    ...overrides,
  };
}

describe('showsTurnRail', () => {
  it("shows the rail in Chat's transcript with two turns, room and a fine pointer", () => {
    expect(showsTurnRail(inputs())).toBe(true);
    expect(showsTurnRail(inputs({}, { width: 1200, readingHeight: 640 }))).toBe(true);
  });

  it('hides it outside the transcript or under the Tasks and subagents window', () => {
    expect(showsTurnRail(inputs({ tab: 'trajectory' }))).toBe(false);
    expect(showsTurnRail(inputs({ tab: 'context' }))).toBe(false);
    expect(showsTurnRail(inputs({ showingSubagent: true }))).toBe(false);
    expect(showsTurnRail(inputs({ activityVisible: true }))).toBe(false);
  });

  it('hides it with fewer than two turns to mark', () => {
    expect(showsTurnRail(inputs({ navigationEntries: TWO_TURNS.slice(0, 1) }))).toBe(false);
    expect(showsTurnRail(inputs({ navigationEntries: [] }))).toBe(false);
  });

  it('hides it in a column narrower than 720px, a band lower than 200px, or for a coarse pointer', () => {
    expect(showsTurnRail(inputs({}, { width: 719 }))).toBe(false);
    expect(showsTurnRail(inputs({}, { readingHeight: 199 }))).toBe(false);
    expect(showsTurnRail(inputs({}, { finePointer: false }))).toBe(false);
  });
});
