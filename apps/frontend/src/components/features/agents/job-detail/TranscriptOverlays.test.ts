import { describe, expect, it } from 'vitest';

import type { ConversationTurnNavigationEntry } from '../conversation/conversationTurnNavigation';
import { chatColumnPadding, showsTurnRail } from './TranscriptOverlays';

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

describe('chatColumnPadding', () => {
  it('keeps 1rem on each side without the rail', () => {
    expect(chatColumnPadding(false, 800)).toBe('px-4');
    expect(chatColumnPadding(false, 1600)).toBe('px-4');
  });

  it('leaves the rail 2.5rem on the right while the column reaches it', () => {
    expect(chatColumnPadding(true, 720)).toBe('pl-4 pr-10');
    // Up to a pixel short of 64rem: the 48rem column and 8rem on each side.
    expect(chatColumnPadding(true, 64 * 16 - 1)).toBe('pl-4 pr-10');
  });

  it('keeps 1rem on each side once the column has 8rem free beside it, where the rail is', () => {
    expect(chatColumnPadding(true, 64 * 16)).toBe('px-4');
    // At 1440px beside the sidebar Chat is about 1147px, and at 1880px about 1587px.
    expect(chatColumnPadding(true, 1147)).toBe('px-4');
    expect(chatColumnPadding(true, 1587)).toBe('px-4');
  });
});
