// The small icons the product window draws, in the current text colour. They
// are drawings of the app's own, for the likeness, and hidden from assistive
// technology with the rest of the window.

import type { ReactNode } from 'react';
import type { DemoStep } from './demoScript';

function Icon({
  size = 12,
  className,
  children,
}: {
  size?: number;
  className?: string;
  children: ReactNode;
}) {
  return (
    <svg
      aria-hidden="true"
      className={className}
      width={size}
      height={size}
      viewBox="0 0 16 16"
      fill="none"
      stroke="currentColor"
      strokeWidth={1.4}
      strokeLinecap="round"
      strokeLinejoin="round"
    >
      {children}
    </svg>
  );
}

export function PlusIcon() {
  return (
    <Icon size={13}>
      <path d="M8 3v10M3 8h10" />
    </Icon>
  );
}

export function SendIcon() {
  return (
    <Icon>
      <path d="M8 13V3M3.5 7.5 8 3l4.5 4.5" strokeWidth={1.7} />
    </Icon>
  );
}

export function ChevronIcon() {
  return (
    <Icon size={11}>
      <path d="m4 6 4 4 4-4" />
    </Icon>
  );
}

export function CheckMark({ className }: { className?: string }) {
  return (
    <Icon className={className}>
      <path d="m3.5 8.3 3 3 6-6.3" strokeWidth={1.6} />
    </Icon>
  );
}

export function CheckIcon() {
  return (
    <Icon size={13}>
      <circle cx="8" cy="8" r="6.3" />
      <path d="m5.4 8.2 1.8 1.8 3.5-3.8" />
    </Icon>
  );
}

export function PullRequestIcon() {
  return (
    <Icon size={14}>
      <circle cx="4.5" cy="3.5" r="1.8" />
      <circle cx="4.5" cy="12.5" r="1.8" />
      <circle cx="11.5" cy="12.5" r="1.8" />
      <path d="M4.5 5.3v5.4M11.5 10.7V7.5a2 2 0 0 0-2-2H7" />
    </Icon>
  );
}

export function PencilIcon() {
  return (
    <Icon size={11}>
      <path d="m3 13 .6-2.8L11 2.8l2.2 2.2-7.4 7.4L3 13Z" />
    </Icon>
  );
}

export function FolderIcon() {
  return (
    <Icon>
      <path d="M2 4.5h4l1.3 1.6H14v6.4H2v-8Z" />
    </Icon>
  );
}

export function ArchiveIcon() {
  return (
    <Icon>
      <path d="M2.5 3h11v3h-11zM3.5 6v7h9V6M6.5 9h3" />
    </Icon>
  );
}

export function DotsIcon() {
  return (
    <Icon size={14}>
      <path d="M3.5 8h.01M8 8h.01M12.5 8h.01" strokeWidth={2} />
    </Icon>
  );
}

export function SlidersIcon() {
  return (
    <Icon size={13}>
      <path d="M2.5 5h5M11 5h2.5M2.5 11h2.5M8.5 11h5" />
      <circle cx="9.2" cy="5" r="1.6" />
      <circle cx="6.8" cy="11" r="1.6" />
    </Icon>
  );
}

export function PanelIcon() {
  return (
    <Icon size={13}>
      <rect x="2.2" y="3" width="11.6" height="10" rx="1.8" />
      <path d="M9.6 3v10" />
    </Icon>
  );
}

// A page, a pencil, a prompt, and the plug of a connected tool.
const STEP_PATHS: Record<DemoStep['kind'], string> = {
  read: 'M4 2.5h5l3 3v8H4v-11ZM9 2.5v3h3M6 9h4M6 11h3',
  edit: 'm3 13 .6-2.8L11 2.8l2.2 2.2-7.4 7.4L3 13Z',
  run: 'M2.5 3.5h11v9h-11zM5 6.5 7 8 5 9.5M8.5 10h2.5',
  tool: 'M6 2.5v3M10 2.5v3M4.5 5.5h7v2.2a3.5 3.5 0 0 1-7 0V5.5ZM8 11.2v2.3',
};

/** The icon on a tool call's chip. */
export function StepIcon({ kind }: { kind: DemoStep['kind'] }) {
  return (
    <Icon>
      <path d={STEP_PATHS[kind]} />
    </Icon>
  );
}

export function SearchIcon() {
  return (
    <Icon>
      <circle cx="7" cy="7" r="4" />
      <path d="m10 10 3 3" />
    </Icon>
  );
}

/** A folder with a plus: the list's New project. */
export function NewProjectIcon() {
  return (
    <Icon>
      <path d="M13.5 8v4a1 1 0 0 1-1 1h-9a1 1 0 0 1-1-1V5a1 1 0 0 1 1-1h4M12 2v4M10 4h4" />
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
    <Icon size={11}>
      <path d="M13 3v5a1 1 0 0 1-1 1H4M6.5 6.5 4 9l2.5 2.5" />
    </Icon>
  );
}

export function ExpandIcon() {
  return (
    <Icon>
      <path d="M3 6V3h3M10 3h3v3M13 10v3h-3M6 13H3v-3" />
    </Icon>
  );
}

export function CloseIcon() {
  return (
    <Icon>
      <path d="m4 4 8 8M12 4l-8 8" />
    </Icon>
  );
}
