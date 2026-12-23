// How one conversation's command executions read. The server filters, counts and sorts.

import type { CommandExecutionApi } from '@/lib/api/agents';
import { cutText } from '@/lib/cutText';

export const COMMAND_FILTERS = ['all', 'failed', 'slow', 'background'] as const;
export const COMMAND_SORTS = ['latest', 'slowest'] as const;

export const OUTPUT_CLIP = 4_000;

export function clip(text: string, limit: number): string {
  return text.length > limit ? `${cutText(text, limit)}…` : text;
}

/** A cutoff a reader can check at a round scale. */
export function cutoffLabel(ms: number): string {
  if (ms % 60_000 === 0) return `${ms / 60_000}m`;
  if (ms % 1_000 === 0) return `${ms / 1_000}s`;
  return `${ms}ms`;
}

export function statusTone(status: CommandExecutionApi['status']): {
  glyph: string;
  className: string;
} {
  if (status === 'running') return { glyph: '◐', className: 'text-sky-600 dark:text-sky-400' };
  if (status === 'completed') return { glyph: '✓', className: 'text-status-success' };
  if (status === 'failed') return { glyph: '✕', className: 'text-status-error' };
  return { glyph: '⊘', className: 'text-muted' };
}
