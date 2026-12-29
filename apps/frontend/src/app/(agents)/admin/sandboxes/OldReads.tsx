import { clockTime } from '@/components/features/admin/list/listTime';
import { Callout } from '@/components/ui/Callout';
import { RetryNotice } from '@/components/ui/RetryNotice';

import { listed } from '../settings/settingSecrets';

/** A part of the page whose read failed. */
export interface OldRead {
  what: 'list' | 'figures' | 'counts';
  /** When what it shows was read, in milliseconds; null when it was never read. */
  readAt: number | null;
  reason: string;
}

/** Each time with the parts that show it. The list alone needs no name: it is under the words. */
function words(reads: OldRead[]): string {
  const byTime = new Map<string | null, string[]>();
  for (const { what, readAt } of reads) {
    const time = readAt === null ? null : clockTime(readAt);
    byTime.set(time, [...(byTime.get(time) ?? []), what]);
  }
  return [...byTime]
    .map(([time, parts]) => {
      if (time === null) return `Could not read the ${listed(parts)}.`;
      const named = reads.length === 1 && parts[0] === 'list' ? '' : ` the ${listed(parts)}`;
      return `Could not refresh${named}. Showing ${time}.`;
    })
    .join(' ');
}

/** Which parts of the page are from before a read that failed, and from when. */
export function OldReads({
  reads,
  busy,
  onRetry,
}: {
  reads: OldRead[];
  busy: boolean;
  onRetry: () => void;
}) {
  if (reads.length === 0) return null;
  return (
    <Callout className="text-sm">
      <RetryNotice
        tone="quiet"
        message={<span className="text-foreground">{words(reads)}</span>}
        detail={reads[0].reason}
        label="Try again"
        busy={busy}
        onRetry={onRetry}
        className="justify-between"
      />
    </Callout>
  );
}
