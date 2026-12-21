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
