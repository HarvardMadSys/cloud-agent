import type { ReactNode } from 'react';
import { useT } from '@/components/providers';
import type { RowStatus } from './ConversationStatusIcon';
import { SessionReviewBadge } from './SessionReviewBadge';

interface RowWordsProps {
  title: ReactNode;
  status: RowStatus;
  /** The run waits for an answer to a question. */
  review: boolean;
  /** The task's project, in a list where the row says it. */
  place: ReactNode;
  activity: string | null;
  className: string;
}

/** A row's title and, in a flat list, its project under it. */
export function RowWords({ title, review, place, className }: RowWordsProps) {
  return (
    <span className={`min-w-0 flex-1 truncate ${className}`}>
      {title}
      <SessionReviewBadge shown={review} className="block truncate text-[12px]" />
      {place ? (
        <span className="mt-0.5 block truncate text-[12px] font-normal text-secondary">
          {place}
        </span>
      ) : null}
    </span>
  );
}

/** A task at work or failed says so; the others are at rest and have only their mark. */
const SAYS_STATE: readonly RowStatus[] = ['queued', 'running', 'failed'];

/** The task's state in words, its project, and when it last moved. */
function StateLine({
  status,
  place,
  activity,
}: Pick<RowWordsProps, 'status' | 'place' | 'activity'>) {
  const t = useT();
  const state = t(`conversation.state.${status}`);
  if (status === 'review' || status === 'signIn') {
    return <span className="font-medium text-status-warning">{state}</span>;
  }
  const said = SAYS_STATE.includes(status);
  return (
    <>
      {said ? (
        <span className={status === 'failed' ? 'text-status-error' : ''}>{state}</span>
      ) : null}
      {said && place ? ' · ' : null}
      {place}
      {(said || place) && activity ? ' · ' : null}
      {activity}
    </>
  );
}

/** The same on a phone, where every row has a second line, and that says what the mark means. */
export function PhoneRowWords({ title, status, place, activity, className }: RowWordsProps) {
  return (
    <span className={`min-w-0 flex-1 ${className}`}>
      <span className="block truncate">{title}</span>
      <span className="block truncate text-[13px] font-normal leading-[18px] text-secondary">
        <StateLine status={status} place={place} activity={activity} />
      </span>
    </span>
  );
}
