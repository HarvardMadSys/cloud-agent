import { MCP_LOGO } from '@/components/ui/mcpLogo';
import type { ToolKind } from './toolSummary';

export function Chevron({ className = '' }: { className?: string }) {
  return (
    <svg
      aria-hidden="true"
      className={`h-4 w-4 ${className}`}
      fill="none"
      viewBox="0 0 24 24"
      stroke="currentColor"
      strokeWidth={2}
    >
      <path strokeLinecap="round" strokeLinejoin="round" d="m9 18 6-6-6-6" />
    </svg>
  );
}

/** Each kind's outline, drawn on a 24px grid. */
const TOOL_PATHS: Record<ToolKind, string> = {
  read: 'M14 3H7a1 1 0 0 0-1 1v16a1 1 0 0 0 1 1h10a1 1 0 0 0 1-1V7l-4-4Zm0 0v4h4M9.5 12h5m-5 4h5',
  file: 'M14 3H7a1 1 0 0 0-1 1v16a1 1 0 0 0 1 1h10a1 1 0 0 0 1-1V7l-4-4Zm0 0v4h4',
  search: 'M11 18a7 7 0 1 0 0-14 7 7 0 0 0 0 14Zm9 2-4.05-4.05',
  command:
    'm7 8 4 4-4 4m6 0h4M4 4h16a1 1 0 0 1 1 1v14a1 1 0 0 1-1 1H4a1 1 0 0 1-1-1V5a1 1 0 0 1 1-1Z',
  edit: 'M16.86 4.49a1.5 1.5 0 0 1 2.12 0l.53.53a1.5 1.5 0 0 1 0 2.12L8.53 18.12 4 19.5l1.38-4.53L16.86 4.49Z',
  web: 'M12 21a9 9 0 1 0 0-18 9 9 0 0 0 0 18Zm-9-9h18M12 3c2.3 2.4 3.5 5.4 3.5 9s-1.2 6.6-3.5 9c-2.3-2.4-3.5-5.4-3.5-9s1.2-6.6 3.5-9Z',
  subagent:
    'M12 4v3M8 7h8a3 3 0 0 1 3 3v6a3 3 0 0 1-3 3H8a3 3 0 0 1-3-3v-6a3 3 0 0 1 3-3Zm1.5 6v1.5m5-1.5v1.5M2.5 12v3m19-3v3',
  tasks: 'm4 6 1.5 1.5L8 5m3 1h9M4 12l1.5 1.5L8 11m3 1h9M4 18l1.5 1.5L8 17m3 1h9',
  mcp: MCP_LOGO.d,
  question:
    'M20 11.5a8 8 0 0 1-11.6 7.1L4 20l1.4-4.4A8 8 0 1 1 20 11.5ZM9.9 9.4a2.15 2.15 0 1 1 3 2c-.55.2-.9.65-.9 1.2v.2M12 15.2h.01',
  other: 'M14.7 6.3a5 5 0 0 0-6.4 6.4l-5 5a2.12 2.12 0 0 0 3 3l5-5a5 5 0 0 0 6.4-6.4l-3 3-3-3 3-3Z',
};

/** The lines' width, for a kind that is not drawn at 2. */
const TOOL_WEIGHTS: Partial<Record<ToolKind, number>> = {
  subagent: 1.8,
  mcp: MCP_LOGO.strokeWidth,
};

export function ToolIcon({ kind, className = '' }: { kind: ToolKind; className?: string }) {
  return (
    <svg
      aria-hidden="true"
      data-tool-kind={kind}
      className={`h-4 w-4 shrink-0 ${className || 'text-gray-500 dark:text-gray-400'}`}
      fill="none"
      viewBox="0 0 24 24"
      stroke="currentColor"
      strokeWidth={TOOL_WEIGHTS[kind] ?? 2}
    >
      <path strokeLinecap="round" strokeLinejoin="round" d={TOOL_PATHS[kind]} />
    </svg>
  );
}

/** A failed call's mark, which says enough: its words are only for assistive technology. */
export function FailedMark({ label }: { label: string }) {
  return (
    <span
      data-outcome="failed"
      className="inline-flex shrink-0 items-center gap-1 text-status-error"
    >
      <svg
        aria-hidden="true"
        className="h-3.5 w-3.5 shrink-0"
        fill="none"
        viewBox="0 0 24 24"
        stroke="currentColor"
        strokeWidth={2.25}
        strokeLinecap="round"
        strokeLinejoin="round"
      >
        <circle cx="12" cy="12" r="8.5" />
        <path d="m9.25 9.25 5.5 5.5m0-5.5-5.5 5.5" />
      </svg>
      <span className="sr-only">{label}</span>
    </span>
  );
}
