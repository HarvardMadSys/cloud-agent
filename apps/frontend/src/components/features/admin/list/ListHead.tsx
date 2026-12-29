'use client';

import { useRef, type ComponentProps, type ReactNode } from 'react';
import { Callout } from '@/components/ui/Callout';
import type { ChoiceItem } from '@/components/ui/choiceItems';
import { PageHeader } from '@/components/ui/PageHeader';
import { RetryNotice } from '@/components/ui/RetryNotice';
import { TabStrip, type TabLink } from '@/components/ui/TabStrip';
import { LIST_AREA } from './listFolds';
import { clockTime } from './listTime';
import { useListWords } from './listWords';

/** The top of a list's page: its title, its actions, and the tabs of the lists it has. */
export function ListHead<T extends string>({
  tabs,
  ...header
}: Omit<ComponentProps<typeof PageHeader>, 'back' | 'mark'> & {
  /** With `onChange` they switch between lists of this page, and with links lead to other pages. */
  tabs?:
    | { label: string; items: readonly TabLink[]; current: string; onChange?: undefined }
    | {
        label: string;
        items: readonly ChoiceItem<T>[];
        current: T;
        onChange: (value: T) => void;
      };
}) {
  // It takes the focus where a drawer closes over a list without rows (`rowOpener`).
  const title = useRef<HTMLHeadingElement>(null);
  return (
    <div className="flex min-w-0 flex-col gap-3">
      <PageHeader titleRef={title} {...header} />
      {tabs?.onChange ? <TabStrip kind="pressed" {...tabs} /> : null}
      {tabs && !tabs.onChange ? <TabStrip kind="link" {...tabs} /> : null}
    </div>
  );
}

/** Over rows from an earlier read, once a later one has failed: when they were read, and why. */
export function ListStale({
  readAt,
  reason,
  busy,
  onRetry,
}: {
  /** When the rows on screen were read, in milliseconds. */
  readAt: number;
  reason: string;
  busy?: boolean;
  onRetry?: () => void;
}) {
  const words = useListWords();
  return (
    <Callout className="text-sm">
      <RetryNotice
        tone="quiet"
        message={
          <span className="text-foreground">
            {words.stale(clockTime(readAt, undefined, words.time))}
          </span>
        }
        detail={reason}
        label={words.retry}
        busy={busy}
        onRetry={onRetry}
        className="justify-between"
      />
    </Callout>
  );
}

/** The column a list is laid out in: its bar, then its rows. Its width says which columns fold. */
export function ListArea({ children }: { children: ReactNode }) {
  return <div className={`${LIST_AREA} flex min-w-0 flex-col gap-3`}>{children}</div>;
}
