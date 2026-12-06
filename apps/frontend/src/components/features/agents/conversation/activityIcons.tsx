// The icons of the transcript's activity: the chevron that opens a disclosure,
// the kind of tool a call used, and the subagents whose calls a chip counts.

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

export function ToolIcon({ tool }: { tool: string }) {
  const normalized = tool.toLowerCase();
  let path =
    'M14.7 6.3a5 5 0 0 0-6.4 6.4l-5 5a2.12 2.12 0 0 0 3 3l5-5a5 5 0 0 0 6.4-6.4l-3 3-3-3 3-3Z';
  if (['read', 'search', 'grep', 'glob'].some((name) => normalized.includes(name))) {
    path =
      'M12 6.25c-2.5-2-6.5-2-9 0v12c2.5-2 6.5-2 9 0 2.5-2 6.5-2 9 0v-12c-2.5-2-6.5-2-9 0Zm0 0v12';
  } else if (
    ['bash', 'command', 'exec', 'shell', 'terminal'].some((name) => normalized.includes(name))
  ) {
    path =
      'm7 8 4 4-4 4m6 0h4M4 4h16a1 1 0 0 1 1 1v14a1 1 0 0 1-1 1H4a1 1 0 0 1-1-1V5a1 1 0 0 1 1-1Z';
  } else if (['edit', 'write', 'patch'].some((name) => normalized.includes(name))) {
    path =
      'M16.86 4.49a1.5 1.5 0 0 1 2.12 0l.53.53a1.5 1.5 0 0 1 0 2.12L8.53 18.12 4 19.5l1.38-4.53L16.86 4.49Z';
  }
  return (
    <svg
      aria-hidden="true"
      className="h-4 w-4 shrink-0 text-gray-500 dark:text-gray-400"
      fill="none"
      viewBox="0 0 24 24"
      stroke="currentColor"
      strokeWidth={2}
    >
      <path strokeLinecap="round" strokeLinejoin="round" d={path} />
    </svg>
  );
}

export function SubagentsIcon() {
  return (
    <svg
      aria-hidden="true"
      className="h-4 w-4 shrink-0 text-gray-500 dark:text-gray-400"
      fill="none"
      viewBox="0 0 24 24"
      stroke="currentColor"
      strokeWidth={2}
    >
      <path
        strokeLinecap="round"
        strokeLinejoin="round"
        d="M12 8a3 3 0 1 1-6 0 3 3 0 0 1 6 0ZM3 20a6 6 0 0 1 12 0m1-14.87a3 3 0 0 1 0 5.74M18 14.5a6 6 0 0 1 3 5.5"
      />
    </svg>
  );
}
