// A call as its row says it: what it did in plain words, and how that came out.

import type { Translator } from '@/lib/i18n/translate';
import type { ToolUseEvent } from '../../types';
import { toolKind, toolSummary, type ToolKind } from '../toolSummary';

export interface StepReading {
  /** What it did: the agent's own description, or words made from the call. */
  title: string;
  /** How it came out, on one line. Absent when nothing recorded says. */
  result?: string;
  /** Only a failed call: a stopped, cancelled or skipped one did nothing wrong. */
  failed: boolean;
  running: boolean;
  icon: ToolKind;
  /** The whole call, for a tooltip and for assistive technology. */
  summary: string;
  durationMs?: number;
}

/** `calls` is one call, or neighbouring edits of one file. */
export function readStep(calls: readonly ToolUseEvent[], _t: Translator): StepReading {
  const event = calls[0];
  const summary = toolSummary(event);
  return {
    title: summary,
    failed: event.resultState === 'failed',
    running: event.resultState === 'waiting',
    icon: toolKind(event),
    summary,
    durationMs: event.durationMs,
  };
}
