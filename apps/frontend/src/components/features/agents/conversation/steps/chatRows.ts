// The rows of a transcript, the same at every level, and how each level draws them. Pure, so that
// "a level only adds" can be tested.

import type { AgentEvent } from '../../types';
import type { TranscriptPresentation } from '../transcriptPresentation';
import type { ChatBlock, ChatRow } from './types';

export interface ChatRowOptions {
  jobId: string;
  /** The turn is running and shows its live attempt. */
  live?: boolean;
  /** The turn ended as it should: a failed call in it was recovered from. */
  completed?: boolean;
}

export function chatRows(_events: readonly AgentEvent[], _options: ChatRowOptions): ChatRow[] {
  return [];
}

/** What `level` draws, in order. */
export function chatBlocks(
  rows: readonly ChatRow[],
  _level: TranscriptPresentation,
  _options: ChatRowOptions,
): ChatBlock[] {
  return rows.map((row) => ({ kind: 'row', row }));
}
