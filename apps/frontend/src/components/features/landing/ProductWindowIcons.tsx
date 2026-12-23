// Drawings of the app's own icons, for the likeness, hidden from assistive technology. Most are on
// the app's 24px grid, with its own paths.

import type { ReactNode } from 'react';
import type { DemoStep } from './demoScript';

function Icon({
  size = 13,
  weight = 1.8,
  grid = 24,
  className,
  children,
}: {
  size?: number;
  weight?: number;
  grid?: 16 | 20 | 24;
  className?: string;
  children: ReactNode;
}) {
  return (
    <svg
      aria-hidden="true"
      className={className}
      width={size}
      height={size}
      viewBox={`0 0 ${grid} ${grid}`}
      fill="none"
      stroke="currentColor"
      strokeWidth={weight}
      strokeLinecap="round"
      strokeLinejoin="round"
    >
      {children}
    </svg>
  );
}

export function PlusIcon({ size = 14, className }: { size?: number; className?: string }) {
  return (
    <Icon size={size} className={className}>
      <path d="M12 5v14M5 12h14" />
    </Icon>
  );
}

export function SendIcon() {
  return (
    <Icon size={14} weight={2}>
      <path d="M12 19V5m-6 6 6-6 6 6" />
    </Icon>
  );
}

export function ChevronIcon() {
  return (
    <Icon grid={16} size={11} weight={1.75}>
      <path d="m4 6 4 4 4-4" />
    </Icon>
  );
}

export function CheckMark({ className }: { className?: string }) {
  return (
    <Icon className={className} weight={2.25}>
      <path d="m6 12 4 4 8-9" />
    </Icon>
  );
}

/** How a task in the list stands, in the app's own marks: at work, or finished. */
export function TaskMark({ running, className }: { running: boolean; className: string }) {
  return (
    <svg
      aria-hidden="true"
      className={className}
      width={10}
      height={10}
      viewBox="0 0 12 12"
      fill="none"
      stroke="currentColor"
      strokeLinecap="round"
      strokeLinejoin="round"
    >
      {running ? (
        <>
          <circle cx="6" cy="6" r="4.75" strokeWidth={1.4} />
          <circle cx="6" cy="6" r="2.1" fill="currentColor" stroke="none" />
        </>
      ) : (
        <path d="M2.5 6.5 5 9l4.5-5.5" strokeWidth={1.7} />
      )}
    </svg>
  );
}

export function CheckIcon() {
  return (
    <Icon weight={2}>
      <circle cx="12" cy="12" r="9" />
      <path d="m8 12 3 3 5-6" />
    </Icon>
  );
}

export function PullRequestIcon() {
  return (
    <Icon grid={16} size={14} weight={1.4}>
      <circle cx="4.5" cy="3.5" r="1.8" />
      <circle cx="4.5" cy="12.5" r="1.8" />
      <circle cx="11.5" cy="12.5" r="1.8" />
      <path d="M4.5 5.3v5.4M11.5 10.7V7.5a2 2 0 0 0-2-2H7" />
    </Icon>
  );
}

export function PencilIcon() {
  return (
    <Icon>
      <path d="M4 20h4L18.5 9.5a2.1 2.1 0 0 0-4-4L4 16v4ZM13.5 6.5l4 4" />
    </Icon>
  );
}

export function ArchiveIcon() {
  return (
    <Icon grid={16} weight={1.2} size={14}>
      <rect x="2" y="3" width="12" height="3" rx="1" />
      <path d="M3 6v5.5A1.5 1.5 0 0 0 4.5 13h7a1.5 1.5 0 0 0 1.5-1.5V6M6.5 9h3" />
    </Icon>
  );
}

export function DotsIcon() {
  return (
    <svg aria-hidden="true" width={14} height={14} viewBox="0 0 24 24" fill="currentColor">
      <circle cx="5" cy="12" r="1.75" />
      <circle cx="12" cy="12" r="1.75" />
      <circle cx="19" cy="12" r="1.75" />
    </svg>
  );
}

/** How much of the agent's activity the chat shows, in the task's bar. */
export function SlidersIcon() {
  return (
    <Icon size={14}>
      <path d="M3 6h7m4 0h7M3 12h12m4 0h2M3 18h3m4 0h11" />
      <circle cx="12" cy="6" r="2" />
      <circle cx="17" cy="12" r="2" />
      <circle cx="8" cy="18" r="2" />
    </Icon>
  );
}

/** The prompt options, in the box's bar. */
export function OptionsIcon() {
  return (
    <Icon grid={20} size={14} weight={1.5}>
      <path d="M3.5 6h7m4 0h2M3.5 14h2m4 0h7M12.5 4v4M7.5 12v4" />
    </Icon>
  );
}

export function TodosIcon() {
  return (
    <Icon size={14}>
      <path d="m4 6 1.5 1.5L8 5M11 6h9m-16 6 1.5 1.5L8 11m3 1h9m-16 6 1.5 1.5L8 17m3 1h9" />
    </Icon>
  );
}

/** Closes the task list, which is on the left. */
export function ListPanelIcon() {
  return (
    <Icon grid={16} size={14} weight={1.3}>
      <rect x="2" y="3" width="12" height="10" rx="2.5" />
      <path d="M6 3v10" />
    </Icon>
  );
}

/** Opens and closes the workspace, which is on the right. */
export function PanelIcon() {
  return (
    <Icon size={14}>
      <rect x="3.5" y="4" width="17" height="16" rx="2" />
      <path d="M14.5 4v16" />
    </Icon>
  );
}

const STEP_PATHS: Record<DemoStep['kind'], string> = {
  read: 'M14 3H7a1 1 0 0 0-1 1v16a1 1 0 0 0 1 1h10a1 1 0 0 0 1-1V7l-4-4Zm0 0v4h4M9.5 12h5m-5 4h5',
  create: 'M14 3H7a1 1 0 0 0-1 1v16a1 1 0 0 0 1 1h10a1 1 0 0 0 1-1V7l-4-4Zm0 0v4h4',
  edit: 'M16.86 4.49a1.5 1.5 0 0 1 2.12 0l.53.53a1.5 1.5 0 0 1 0 2.12L8.53 18.12 4 19.5l1.38-4.53L16.86 4.49Z',
  run: 'm7 8 4 4-4 4m6 0h4M4 4h16a1 1 0 0 1 1 1v14a1 1 0 0 1-1 1H4a1 1 0 0 1-1-1V5a1 1 0 0 1 1-1Z',
  tool: 'M9 3v4m6-4v4M7 7h10v3a5 5 0 0 1-10 0V7Zm5 8v6',
};

/** What a call does, or that it failed. */
export function StepIcon({ kind, failed }: { kind: DemoStep['kind']; failed: boolean }) {
  return (
    <Icon size={14} weight={2}>
      {failed ? (
        <>
          <circle cx="12" cy="12" r="8.5" />
          <path d="m9.25 9.25 5.5 5.5m0-5.5-5.5 5.5" />
        </>
      ) : (
        <path d={STEP_PATHS[kind]} />
      )}
    </Icon>
  );
}

export function TerminalIcon() {
  return (
    <Icon size={14}>
      <path d={STEP_PATHS.run} />
    </Icon>
  );
}

export function SplitIcon() {
  return (
    <Icon weight={1.6}>
      <rect x="3.5" y="4" width="17" height="16" rx="2" />
      <path d="M12 4v16" />
    </Icon>
  );
}

export function TrashIcon() {
  return (
    <Icon>
      <path d="M4 7h16M9 7V4.8c0-.4.4-.8.8-.8h4.4c.4 0 .8.4.8.8V7m-9 0 .8 12.2c.1.9.8 1.8 1.8 1.8h6.8c1 0 1.7-.9 1.8-1.8L18 7" />
    </Icon>
  );
}

/** A page with a line added and a line taken away. */
export function ChangesIcon() {
  return (
    <Icon weight={2}>
      <rect x="4" y="3" width="16" height="18" rx="2.5" />
      <path d="M12 7v6m-3-3h6m-6 7h6" />
    </Icon>
  );
}

export function CopyIcon() {
  return (
    <Icon weight={2}>
      <rect x="9" y="9" width="11" height="11" rx="2" />
      <path d="M5 15V7a2 2 0 0 1 2-2h8" />
    </Icon>
  );
}

export function ForkIcon() {
  return (
    <Icon weight={2}>
      <circle cx="6" cy="5" r="2" />
      <circle cx="18" cy="5" r="2" />
      <circle cx="6" cy="19" r="2" />
      <path d="M6 7v10m12-10v3a4 4 0 0 1-4 4h-4" />
    </Icon>
  );
}

export function OpenPageIcon() {
  return (
    <Icon weight={2}>
      <path d="M14 4h6v6m0-6-9 9M10 5H6a2 2 0 0 0-2 2v11a2 2 0 0 0 2 2h11a2 2 0 0 0 2-2v-4" />
    </Icon>
  );
}

export function SearchIcon() {
  return (
    <Icon size={14}>
      <circle cx="10.5" cy="10.5" r="6.5" />
      <path d="m15.2 15.2 4.8 4.8" />
    </Icon>
  );
}

/** A folder with a plus: the list's New project. */
export function NewProjectIcon() {
  return (
    <Icon size={14}>
      <path d="M14 6h-4L8 3H4a2 2 0 0 0-2 2v14a2 2 0 0 0 2 2h14a2 2 0 0 0 2-2v-7M19 2v8m-4-4h8" />
    </Icon>
  );
}

/** The mark of where a project's code is hosted, drawn as the app draws it beside the project. */
export function GitHubIcon() {
  return (
    <svg aria-hidden="true" width={13} height={13} viewBox="0 0 16 16" fill="currentColor">
      <path d="M8 0C3.58 0 0 3.58 0 8c0 3.54 2.29 6.53 5.47 7.59.4.07.55-.17.55-.38 0-.19-.01-.82-.01-1.49-2.01.37-2.53-.49-2.69-.94-.09-.23-.48-.94-.82-1.13-.28-.15-.68-.52-.01-.53.63-.01 1.08.58 1.23.82.72 1.21 1.87.87 2.33.66.07-.52.28-.87.51-1.07-1.78-.2-3.64-.89-3.64-3.95 0-.87.31-1.59.82-2.15-.08-.2-.36-1.02.08-2.12 0 0 .67-.21 2.2.82a7.6 7.6 0 0 1 4 0c1.53-1.04 2.2-.82 2.2-.82.44 1.1.16 1.92.08 2.12.51.56.82 1.27.82 2.15 0 3.07-1.87 3.75-3.65 3.95.29.25.54.73.54 1.48 0 1.07-.01 1.93-.01 2.2 0 .21.15.46.55.38A8.01 8.01 0 0 0 16 8c0-4.42-3.58-8-8-8Z" />
    </svg>
  );
}

/** The Enter key, on Run. */
export function EnterIcon() {
  return (
    <svg
      aria-hidden="true"
      width={12}
      height={12}
      viewBox="0 0 14 14"
      fill="none"
      stroke="currentColor"
      strokeWidth={1.4}
      strokeLinecap="round"
      strokeLinejoin="round"
    >
      <path d="M11 3v3.5a2 2 0 0 1-2 2H3.5M6 6 3.5 8.5 6 11" />
    </svg>
  );
}

export function ExpandIcon() {
  return (
    <Icon grid={16} size={12} weight={1.4}>
      <path d="M3 6V3h3M10 3h3v3M13 10v3h-3M6 13H3v-3" />
    </Icon>
  );
}

export function CloseIcon() {
  return (
    <Icon>
      <path d="M6 6l12 12M18 6 6 18" />
    </Icon>
  );
}
