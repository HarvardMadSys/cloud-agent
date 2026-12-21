// The marks of the commands that act on the task (`composerCommands.tsx`),
// drawn like the Context command's: a 20-unit box, a 1.5 stroke.

import type { ReactNode } from 'react';

function CommandSvg({ className, children }: { className?: string; children: ReactNode }) {
  return (
    <svg
      aria-hidden="true"
      viewBox="0 0 20 20"
      fill="none"
      stroke="currentColor"
      strokeWidth="1.5"
      strokeLinecap="round"
      strokeLinejoin="round"
      className={className}
    >
      {children}
    </svg>
  );
}

/** A square in a circle: stop the run. */
export function StopCommandIcon({ className }: { className?: string }) {
  return (
    <CommandSvg className={className}>
      <circle cx="10" cy="10" r="7" />
      <rect x="7.5" y="7.5" width="5" height="5" rx="0.75" />
    </CommandSvg>
  );
}

/** An arrow coming round: run the message again. */
export function RetryCommandIcon({ className }: { className?: string }) {
  return (
    <CommandSvg className={className}>
      <path d="M16 10a6 6 0 1 1-1.76-4.24" />
      <path d="M14.5 2.75v3.25h-3.25" />
    </CommandSvg>
  );
}

/** One line splitting in two: a new task from this one. */
export function ForkCommandIcon({ className }: { className?: string }) {
  return (
    <CommandSvg className={className}>
      <circle cx="5.5" cy="4.5" r="1.75" />
      <circle cx="14.5" cy="4.5" r="1.75" />
      <circle cx="5.5" cy="15.5" r="1.75" />
      <path d="M5.5 6.25v7.5M14.5 6.25v1.5a3 3 0 0 1-3 3h-6" />
    </CommandSvg>
  );
}

/** A chip: the model. */
export function ModelCommandIcon({ className }: { className?: string }) {
  return (
    <CommandSvg className={className}>
      <rect x="5" y="5" width="10" height="10" rx="2" />
      <path d="M8 2.5V5M12 2.5V5M8 15v2.5M12 15v2.5M2.5 8H5M2.5 12H5M15 8h2.5M15 12h2.5" />
    </CommandSvg>
  );
}

/** A plus over a minus: the diff. */
export function DiffCommandIcon({ className }: { className?: string }) {
  return (
    <CommandSvg className={className}>
      <path d="M10 3.5v6M7 6.5h6M7 14.5h6" />
      <rect x="3.5" y="2.5" width="13" height="15" rx="2" />
    </CommandSvg>
  );
}

/** An arrow down into a tray: download the log. */
export function ExportCommandIcon({ className }: { className?: string }) {
  return (
    <CommandSvg className={className}>
      <path d="M10 3v9M6.5 8.5 10 12l3.5-3.5" />
      <path d="M3.5 13.5v1.5a2 2 0 0 0 2 2h9a2 2 0 0 0 2-2v-1.5" />
    </CommandSvg>
  );
}
