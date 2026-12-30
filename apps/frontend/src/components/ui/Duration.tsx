import type { ReactNode } from 'react';
import { durationTip, formatDuration, wholeDuration } from '@/lib/metricFormat';

/**
 * A measured length. Cut, it has its seconds in the tip once it is an hour or more, which a finger
 * and a key cannot reach: the details that open from there say it `whole`.
 */
export function Duration({
  ms,
  whole = false,
  tip,
  className,
  none = null,
}: {
  ms: number | null | undefined;
  /** To the second in the text: in the details of one thing, or where none open. */
  whole?: boolean;
  /** What else the tip says, such as what is counted. */
  tip?: string;
  className?: string;
  /** In place of a length that was not measured. */
  none?: ReactNode;
}) {
  const length = whole ? wholeDuration(ms) : formatDuration(ms);
  if (length === null) return none;
  return (
    <span title={whole ? tip : durationTip(ms, tip)} className={className}>
      {length}
    </span>
  );
}
