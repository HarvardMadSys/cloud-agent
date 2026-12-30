// How one conversation's command executions read. The server filters, counts and sorts.

import type { CommandExecutionApi } from '@/lib/api/agents';
import { cutText } from '@/lib/cutText';

export const COMMAND_FILTERS = ['all', 'failed', 'slow', 'background'] as const;
export const COMMAND_SORTS = ['latest', 'slowest'] as const;

export function clip(text: string, limit: number): string {
  return text.length > limit ? `${cutText(text, limit)}…` : text;
}

export function statusTone(status: CommandExecutionApi['status']): {
  glyph: string;
  className: string;
} {
  if (status === 'running') return { glyph: '◐', className: 'text-status-info' };
  if (status === 'completed') return { glyph: '✓', className: 'text-status-success' };
  if (status === 'failed') return { glyph: '✕', className: 'text-status-error' };
  return { glyph: '⊘', className: 'text-muted' };
}
