'use client';

import Link from 'next/link';
import { useId, useLayoutEffect, useRef, useState, type ReactNode } from 'react';

import { listTime } from '@/components/features/admin/list/listTime';
import type { Saved, SettingField, SettingValue } from '@/components/features/admin/values/types';
import { isChange } from '@/components/features/admin/values/words';
import { useSignedInAccount } from '@/components/providers/AuthProvider';
import { Badge } from '@/components/ui/Badge';
import { Bone } from '@/components/ui/Bone';
import { Button } from '@/components/ui/Button';
import { Drawer } from '@/components/ui/Drawer';
import { EmptyState } from '@/components/ui/EmptyState';
import { ShowMore } from '@/components/ui/ShowMore';
import type { SettingPlace } from '@/lib/api/admin';
import type { SettingChange } from '@/lib/api/adminConfiguration';

import { useAdminView } from '../adminKept';
import { AuditActor } from '../audit/AuditActor';
import { describeActorByName } from '../audit/describe';
import { auditHref } from '../audit/filters';
import { DETAIL_LINK } from '../console';
import { LoadMore } from '../CursorList';
import { Outlined } from '../outlines';
import { ReadNotice } from '../ReadNotice';
import { settingHistory } from '../reads/settings';
import { Time } from '../shared';
import { useAdminRead } from '../useAdminRead';
import { useCursorPages } from '../useCursorPages';
import { changeInWords, placeOf, recordedInWords, recordedValue, UNTOLD } from './recorded';

/** `Yesterday, 18:20 by Ada Marsh`. */
function Told({ change }: { change: SettingChange | undefined }) {
  if (!change) return 'Never';
  const { by, at, origin } = change;
  if (!by || !at) return UNTOLD[origin];
  const { label, title } = describeActorByName(by, null);
  return (
    <span className="flex min-w-0 gap-x-1">
      <Time value={at} className="shrink-0">
        {listTime(at)}
      </Time>
      <span title={title ?? label} className="truncate">
        by {label}
      </span>
    </span>
  );
}

/** The settings' own read says so. */
const ignoreDenied = () => {};

/** Who changed a setting last, read as its notes open. */
export function LastChange({ place, reading }: { place: SettingPlace; reading: ReactNode }) {
  const view = useAdminView(settingHistory, place, 1, null);
  const { data, error } = useAdminRead(view, 0, ignoreDenied);
  if (data) return <Told change={data.changes[0]} />;
  return error === null ? reading : <span title={error}>Could not read</span>;
}

const PAGE = 50;
const ENTRY =
  'grid min-h-[61px] grid-cols-[minmax(0,1fr)_auto] content-center items-center gap-x-3 border-b border-border/60 py-[11px]';

interface HistoryPage {
  changes: SettingChange[];
  next_cursor: number | null;
}

const merge = (previous: HistoryPage, next: HistoryPage): HistoryPage => ({
  ...next,
  changes: [...previous.changes, ...next.changes],
});

/** The first lines of a long value, and the button that shows the rest. */
function Value({ id, children }: { id: string; children: string }) {
  const [open, setOpen] = useState(false);
  const [cut, setCut] = useState(false);
  const text = useRef<HTMLSpanElement>(null);
  useLayoutEffect(() => {
    if (!open && text.current) setCut(text.current.scrollHeight > text.current.clientHeight + 1);
  }, [open, children]);
  return (
    <>
      <span
        ref={text}
        id={id}
        className={`min-w-0 whitespace-pre-wrap font-medium [overflow-wrap:anywhere] ${open ? '' : 'line-clamp-3'}`}
      >
        {children}
      </span>
      {cut || open ? (
        <ShowMore open={open} onClick={() => setOpen(!open)} className="basis-full">
          {open ? 'Show less' : 'Show all'}
        </ShowMore>
      ) : null}
    </>
  );
}

/** One value that the setting had. */
function Entry({
  value,
  tooLong = false,
  inUse = false,
  from,
  note,
  onUse,
}: {
  value: string;
  /** Only its start was recorded. */
  tooLong?: boolean;
  inUse?: boolean;
  /** Who saved it and when, or what else there is to say of where it came from. */
  from: ReactNode;
  note?: string | null;
  onUse?: () => void;
}) {
  const id = useId();
  return (
    <li className={ENTRY}>
      <div className="min-w-0 text-xs leading-4 text-muted">
        <div className="flex flex-wrap items-center gap-x-2 text-sm leading-5 text-foreground">
          <Value id={id}>{value}</Value>
          {inUse ? <Badge>In use</Badge> : null}
        </div>
        {tooLong ? <p>Too long to keep</p> : null}
        <p className="flex min-w-0 items-baseline gap-x-1">{from}</p>
        {note ? (
          <p className="text-secondary [overflow-wrap:anywhere]">
            <span className="sr-only">Note: </span>
            {note}
          </p>
        ) : null}
      </div>
      {onUse ? (
        <Button size="compact" aria-describedby={id} onClick={onUse}>
          Use again
        </Button>
      ) : null}
    </li>
  );
}

const OUTLINE = Array.from({ length: 3 }, (_, index) => (
  <div key={index} className={ENTRY}>
    <div>
      <Bone className="my-1 h-3 w-24" />
      <Bone className="my-[3px] h-2.5 w-40" />
    </div>
  </div>
));

/**
 * Every value that one setting has had, newest first. `onUse` takes an earlier one into the editor,
 * where it is a change like any other.
 */
export function SettingHistory({
  field,
  saved,
  onUse,
  onDenied,
  onClose,
}: {
  field: SettingField;
  saved: Saved;
  /** Null for the default. */
  onUse: (value: SettingValue | null) => void;
  onDenied: () => void;
  onClose: () => void;
}) {
  const account = useSignedInAccount();
  const place = placeOf(field);
  const list = useCursorPages<HistoryPage>({
    first: useAdminView(settingHistory, place, PAGE, null),
    next: (before) => settingHistory.read(account, place, PAGE, Number(before)),
    merge,
    onDenied,
  });
  const changes = list.page?.changes ?? [];

  /** The button of a value that would be a change, and that the setting still takes. */
  const takeBack = (value: SettingValue | null) => {
    const gone =
      value !== null && field.choices && !field.choices.some((choice) => choice.value === value);
    if (gone || field.readOnly !== undefined || !isChange(field, saved, value)) return undefined;
    return () => onUse(value);
  };
  const entryOf = (change: SettingChange) => {
    const { id, by, at, origin, secret, value, value_cut: cut } = change;
    const again = !change.in_use && !secret && change.value_final === null;
    return (
      <Entry
        key={id ?? origin}
        value={changeInWords(field, change)[1]}
        tooLong={cut !== null}
        inUse={change.in_use === true && !(secret && !value)}
        from={
          by && at ? (
            <>
              <AuditActor actor={by} currentUserId={account} withContact={false} />
              <span aria-hidden="true">·</span>
              <Time value={at} className="shrink-0">
                {listTime(at)}
              </Time>
            </>
          ) : (
            UNTOLD[origin]
          )
        }
        note={change.note}
        onUse={again ? takeBack(recordedValue(field, value)) : undefined}
      />
    );
  };
  // The answer has what was there before the first change only where it was not the default.
  const first = list.hasMore ? undefined : changes.at(-1);
  const wasDefault = first?.origin === 'save' && !first.secret && first.final === null;
  return (
    <Drawer
      title={field.label}
      description={field.path.join(' › ')}
      onClose={onClose}
      backCloses
      lang="en"
    >
      <Outlined
        name="admin:setting-history"
        loading={list.loading}
        label="Loading the history…"
        outline={OUTLINE}
      >
        <ReadNotice
          error={list.error && `Could not read the history: ${list.error}`}
          stale={list.stale}
          what="values"
          label="Try again"
          onRetry={list.retry}
          className="pb-3"
        />
        {list.page && !changes.length ? <EmptyState>Never changed.</EmptyState> : null}
        <ul aria-label="Values">
          {changes.map(entryOf)}
          {wasDefault ? (
            <Entry
              value={recordedInWords(field, null)}
              from={field.document === 'server' ? 'Before the first change' : 'Default'}
              onUse={takeBack(null)}
            />
          ) : null}
        </ul>
        <LoadMore list={list} what="values" className="pt-3" />
        {changes.some(({ id }) => id !== null) ? (
          <Link
            href={auditHref({ setting: place, everyone: true })}
            className={`${DETAIL_LINK} mt-4 inline-flex items-center text-sm [@media(pointer:coarse)]:min-h-11`}
          >
            Open in Audit log
          </Link>
        ) : null}
      </Outlined>
    </Drawer>
  );
}
