import type { ReactNode } from 'react';

/** In px: 10 in a tick box, 12 in a chip, 14 beside small text, 16 in a control, 20 on its own. */
export type IconSize = 10 | 12 | 14 | 16 | 20;

const SIZES: Record<IconSize, string> = {
  10: 'h-2.5 w-2.5',
  12: 'h-3 w-3',
  14: 'h-3.5 w-3.5',
  16: 'h-4 w-4',
  20: 'h-5 w-5',
};

interface IconProps {
  size?: IconSize;
  /** Ink, margin or position. The size comes from `size`. */
  className?: string;
}

function classes({ size = 16, className }: IconProps): string {
  return `${SIZES[size]} shrink-0${className ? ` ${className}` : ''}`;
}

/** An icon drawn in lines, on a 24px grid. */
function line(drawing: ReactNode, strokeWidth = 1.8) {
  return function LineIcon(props: IconProps) {
    return (
      <svg
        aria-hidden="true"
        viewBox="0 0 24 24"
        fill="none"
        stroke="currentColor"
        strokeWidth={strokeWidth}
        strokeLinecap="round"
        strokeLinejoin="round"
        className={classes(props)}
      >
        {drawing}
      </svg>
    );
  };
}

/** An icon drawn as a filled shape, on the grid its path was made for. */
function solid(viewBox: string, drawing: ReactNode) {
  return function SolidIcon(props: IconProps) {
    return (
      <svg aria-hidden="true" viewBox={viewBox} fill="currentColor" className={classes(props)}>
        {drawing}
      </svg>
    );
  };
}

/** Closes a panel, or takes away the thing it sits in. */
export const CloseIcon = line(<path d="M6 6l12 12M18 6 6 18" />);

/** The cross in a dialog's corner: smaller and heavier than the one in a row. */
export const DialogCloseIcon = line(<path d="m7.2 7.2 9.6 9.6M16.8 7.2l-9.6 9.6" />, 1.92);

/** The arrow in front of a way back. */
export const BackIcon = line(<path d="m14 6-6 6 6 6" />);

/** The arrow of a step on, and of a row that opens a further menu. */
export const ForwardIcon = line(<path d="m10 6 6 6-6 6" />);

export const PlusIcon = line(<path d="M12 5v14M5 12h14" />);

/** Marks the chosen row of a menu, and a thing that is done. */
export const CheckIcon = line(<path d="m6 12 4 4 8-9" />, 2.25);

/** The tick in a small box or disc, heavy enough to read at 10px. */
export const TickIcon = line(<path d="m5.5 12.8 4.4 4.3 8.6-9.6" />, 3.8);

export const CheckCircleIcon = line(
  <>
    <circle cx="12" cy="12" r="9" />
    <path d="m8 12 3 3 5-6" />
  </>,
);

export const SearchIcon = line(
  <>
    <circle cx="10.5" cy="10.5" r="6.5" />
    <path d="m15.2 15.2 4.8 4.8" />
  </>,
);

/** Reads again, or changes to another. */
export const RefreshIcon = line(<path d="M19.5 12a7.5 7.5 0 1 1-2.2-5.3M19.5 4.5v3.8h-3.8" />);

/** Narrows a list, or puts it in another order. */
export const FilterIcon = line(<path d="M4 7h16M7 12h10M10 17h4" />);

export const DownloadIcon = line(<path d="M12 4v11m0 0-4-4m4 4 4-4M5 19h14" />);

export const FolderIcon = line(
  <path d="M3 7a2 2 0 0 1 2-2h3.6l2 2H19a2 2 0 0 1 2 2v8a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2V7Z" />,
);

export const TrashIcon = line(
  <path d="M4 7h16M9 7V4.8c0-.4.4-.8.8-.8h4.4c.4 0 .8.4.8.8V7m-9 0 .8 12.2c.1.9.8 1.8 1.8 1.8h6.8c1 0 1.7-.9 1.8-1.8L18 7" />,
);

export const PencilIcon = line(
  <path d="M4 20h4L18.5 9.5a2.1 2.1 0 0 0-4-4L4 16v4ZM13.5 6.5l4 4" />,
);

export const TerminalIcon = line(
  <>
    <rect x="3.5" y="4" width="17" height="16" rx="2" />
    <path d="m7 9 3 3-3 3m5 0h4" />
  </>,
);

/** The three dots of a button that opens a menu of actions. */
export const MoreIcon = solid(
  '0 0 24 24',
  <>
    <circle cx="5" cy="12" r="1.75" />
    <circle cx="12" cy="12" r="1.75" />
    <circle cx="19" cy="12" r="1.75" />
  </>,
);

/** The same dots upright, for a row's own menu. */
export const MoreVerticalIcon = solid(
  '0 0 24 24',
  <>
    <circle cx="12" cy="5" r="1.75" />
    <circle cx="12" cy="12" r="1.75" />
    <circle cx="12" cy="19" r="1.75" />
  </>,
);

export const WarningIcon = solid(
  '0 0 20 20',
  <path
    fillRule="evenodd"
    d="M8.485 2.495c.673-1.167 2.357-1.167 3.03 0l6.28 10.875c.673 1.167-.17 2.625-1.516 2.625H3.72c-1.347 0-2.189-1.458-1.515-2.625L8.485 2.495zM10 6a.75.75 0 01.75.75v3.5a.75.75 0 01-1.5 0v-3.5A.75.75 0 0110 6zm0 9a1 1 0 100-2 1 1 0 000 2z"
    clipRule="evenodd"
  />,
);

export const GitHubMark = solid(
  '0 0 16 16',
  <path d="M8 0C3.58 0 0 3.58 0 8c0 3.54 2.29 6.53 5.47 7.59.4.07.55-.17.55-.38 0-.19-.01-.82-.01-1.49-2.01.37-2.53-.49-2.69-.94-.09-.23-.48-.94-.82-1.13-.28-.15-.68-.52-.01-.53.63-.01 1.08.58 1.23.82.72 1.21 1.87.87 2.33.66.07-.52.28-.87.51-1.07-1.78-.2-3.64-.89-3.64-3.95 0-.87.31-1.59.82-2.15-.08-.2-.36-1.02.08-2.12 0 0 .67-.21 2.2.82.64-.18 1.32-.27 2-.27s1.36.09 2 .27c1.53-1.04 2.2-.82 2.2-.82.44 1.1.16 1.92.08 2.12.51.56.82 1.27.82 2.15 0 3.07-1.87 3.75-3.65 3.95.29.25.54.73.54 1.48 0 1.07-.01 1.93-.01 2.2 0 .21.15.46.55.38A8.01 8.01 0 0 0 16 8c0-4.42-3.58-8-8-8Z" />,
);
