'use client';

import { useT } from '@/components/providers';
import type { ResizablePane } from './useResizablePane';

/** The seam's width in the row, as its `w-[5px]` below. */
export const PANE_SEAM_PX = 5;

const SEAM = 'pointer-events-none absolute inset-y-0 left-1/2 w-px -translate-x-1/2';
const SEAM_AT_REST = 'bg-gray-200 dark:bg-white/10';

/** The seam alone, where the panes cannot be resized yet. */
export function PaneSeam({ className = '' }: { className?: string }): JSX.Element {
  return (
    <div aria-hidden="true" className={`relative w-[5px] shrink-0 ${className}`}>
      <span className={`${SEAM} ${SEAM_AT_REST}`} />
    </div>
  );
}

/**
 * The draggable seam between two panes: a 5px hit area with a 1px line in it, focusable so the
 * width is reachable by keyboard.
 */
export function PaneResizer({
  pane,
  label,
  controls,
  className = '',
}: {
  pane: ResizablePane;
  label: string;
  controls?: string;
  className?: string;
}): JSX.Element {
  const t = useT();
  return (
    <div
      {...pane.resizerProps}
      aria-label={label}
      aria-controls={controls}
      title={t('paneResizer.title', { label })}
      className={`group relative w-[5px] shrink-0 cursor-col-resize touch-none select-none focus:outline-none ${className}`}
    >
      <span
        aria-hidden="true"
        className={`${SEAM} transition-colors ${
          pane.dragging
            ? 'bg-focus'
            : `${SEAM_AT_REST} group-hover:bg-gray-400 dark:group-hover:bg-white/25 group-focus-visible:bg-focus`
        }`}
      />
    </div>
  );
}
