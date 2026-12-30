'use client';

import Link from 'next/link';
import {
  useCallback,
  useEffect,
  useId,
  useLayoutEffect,
  useRef,
  useState,
  type ReactNode,
} from 'react';

import { listTime } from '@/components/features/admin/list/listTime';
import type {
  Saved,
  SavedAt,
  SettingField,
  SettingValue,
} from '@/components/features/admin/values/types';
import { isChange, refusalOf, valueWithout } from '@/components/features/admin/values/words';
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
import { describeActorByName } from '../audit/actors';
import { ComingName } from '../audit/ComingName';
import { auditHref } from '../audit/filters';
import { DETAIL_LINK } from '../console';
import { LoadMore } from '../CursorList';
import { Outlined } from '../outlines';
import { ReadNotice } from '../ReadNotice';
import { settingHistory } from '../reads/settings';
import { Time } from '../shared';
import { useAdminRead } from '../useAdminRead';
import { useCursorPages } from '../useCursorPages';
import type { ServerChoices } from './catalogue';
import {
  changeInWords,
  isNameComing,
  placeOf,
  recordedInWords,
  recordedValue,
  UNTOLD,
} from './recorded';
import { useRecordedNames } from './useRecordedNames';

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
  return error === null ? reading : <span title={error}>Could not be read</span>;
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
        <ShowMore
          open={open}
          onClick={() => setOpen(!open)}
          className="basis-full [@media(pointer:coarse)]:mb-1"
        >
          {open ? 'Show less' : 'Show all'}
        </ShowMore>
      ) : null}
    </>
  );
}

/** An account's name, 44px high under a finger, out of the room between two entries. */
const REACH =
  '[@media(pointer:coarse)]:-mb-6 [@media(pointer:coarse)]:-mt-1 [@media(pointer:coarse)]:pb-6 [@media(pointer:coarse)]:pt-1';

/** One value that the setting had. */
function Entry({
  value,
  coming = false,
  tooLong = false,
  inUse = false,
  from,
  elsewhere,
  note,
  held,
  onUse,
}: {
  value: string;
  /** Whether a name in it is. */
  coming?: boolean;
  /** Only its start was recorded. */
  tooLong?: boolean;
  inUse?: boolean;
  /** Who saved it and when, or what else there is to say of where it came from. */
  from: ReactNode;
  /** Where else its record may be, in a sentence. */
  elsewhere?: string | null;
  note?: string | null;
  /** Whether `onUse` has to wait. */
  held: boolean;
  onUse?: () => void;
}) {
  const id = useId();
  return (
    <li className={ENTRY}>
      <div className="min-w-0 text-xs leading-4 text-muted">
        <div className="flex flex-wrap items-center gap-x-2 text-sm leading-5 text-foreground">
          {coming ? (
            <span id={id}>
              <ComingName coming className="w-32">
                {value}
              </ComingName>
            </span>
          ) : (
            <Value id={id}>{value}</Value>
          )}
          {inUse ? <Badge tone="accent">In use</Badge> : null}
        </div>
        {tooLong ? <p>Too long to keep</p> : null}
        <p className="flex min-w-0 items-baseline gap-x-1">{from}</p>
        {elsewhere ? <p className="text-secondary">{elsewhere}</p> : null}
        {note ? (
          <p className="text-secondary [overflow-wrap:anywhere]">
            <span className="sr-only">Note: </span>
            {note}
          </p>
        ) : null}
      </div>
      {onUse ? (
        <Button size="compact" aria-describedby={id} held={held} onClick={onUse}>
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

/** What is saved as the values on screen have it, so that these and their buttons agree. */
function savedAmong(changes: SettingChange[], field: SettingField, saved: Saved): Saved {
  const now = changes.find((change) => change.in_use);
  // Of a text that was cut, the page has the whole.
  if (!now || now.secret || now.value_final !== null) return saved;
  const value = recordedValue(field, now.value);
  return { ...saved, value: value ?? valueWithout(field, saved), own: value !== null };
}

/** Whether the setting takes `value` today, and it would be a change. */
function canUse(field: SettingField, saved: Saved, value: SettingValue | null): boolean {
  const gone =
    value !== null &&
    field.choices &&
    !field.choices.some((choice) => choice.value === value && !choice.disabled);
  if (gone || field.readOnly !== undefined || refusalOf(field, value) !== null) return false;
  return isChange(field, saved, value);
}

/** What the page has read of the settings. */
export interface PageRead {
  failed: string | null;
  readAgain: () => Promise<unknown>;
}

/**
 * The page and the drawer are read apart. Once one of them has a save that the other does not, the
 * other is read again. `behind` says that the page still has to be: until then the editor may take
 * an earlier value for the one that is saved.
 */
function useBothUpToDate(
  { changes, retry }: { changes: SettingChange[]; retry?: () => void },
  {
    revision,
    place,
    readAgain,
  }: { place: SettingPlace } & Pick<SavedAt, 'revision'> & Pick<PageRead, 'readAgain'>,
) {
  const account = useSignedInAccount();
  // What a lease had on an earlier node of its server counts the revisions of another document.
  const ofThis = changes.filter((one) => (one.allocation_id ?? undefined) === place.allocation_id);
  const recorded = ofThis.find((change) => change.revision !== null)?.revision ?? 0;
  /** The record since which the page has been read, whichever revision it then had. */
  const [readSince, setReadSince] = useState(0);
  const behind = recorded > Math.max(revision, readSince);
  // Where it fails, the page says why.
  const readPage = useCallback(
    () =>
      void readAgain().then(
        () => setReadSince(recorded),
        () => undefined,
      ),
    [readAgain, recorded],
  );
  useEffect(() => {
    if (behind) readPage();
  }, [behind, readPage]);
  /** What the values on screen are not older than. */
  const known = useRef(revision);
  useEffect(() => {
    if (revision <= Math.max(known.current, recorded)) return;
    known.current = revision;
    // A read under way may have been sent before that save.
    settingHistory.forget(account, place, PAGE, null);
    retry?.();
  }, [revision, recorded, account, place, retry]);
  return { behind, readPage };
}

/**
 * Every value that one setting has had, newest first. `onUse` takes an earlier one into the editor,
 * where it is a change like any other.
 */
export function SettingHistory({
  field,
  saved,
  servers,
  page: { failed, readAgain },
  onUse,
  onDenied,
  onClose,
}: {
  field: SettingField;
  saved: SavedAt;
  servers: ServerChoices;
  page: PageRead;
  /** Null for the default. */
  onUse: (value: SettingValue | null) => void;
  onDenied: (cause: unknown) => void;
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
  const { names, ...named } = useRecordedNames(list.page?.changes, servers);
  const changes = list.page?.changes ?? [];
  const { behind, readPage } = useBothUpToDate(
    { changes, retry: list.retry },
    { revision: saved.revision, place, readAgain },
  );
  const now = savedAmong(changes, field, saved);
  const takeBack = (value: SettingValue | null) =>
    canUse(field, now, value) ? () => onUse(value) : undefined;
  /** The newest value that says so, since the others would say the same. */
  const untold = changes.find(({ elsewhere }) => elsewhere);
  const entryOf = (change: SettingChange) => {
    const { id, by, at, origin, secret, value, value_cut: cut } = change;
    const again = !change.in_use && !secret && change.value_final === null;
    return (
      <Entry
        key={id ?? origin}
        value={changeInWords(field, change, names)[1]}
        coming={isNameComing(change, names)}
        tooLong={cut !== null}
        inUse={change.in_use === true && !(secret && !value)}
        from={
          by && at ? (
            <>
              <AuditActor actor={by} currentUserId={account} withContact={false} reach={REACH} />
              <span aria-hidden="true">·</span>
              <Time value={at} className="shrink-0">
                {listTime(at)}
              </Time>
            </>
          ) : (
            UNTOLD[origin]
          )
        }
        elsewhere={change === untold ? change.elsewhere : null}
        note={change.note}
        held={behind}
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
        <ReadNotice
          error={behind && failed ? `Could not read the settings: ${failed}` : null}
          label="Try again"
          onRetry={readPage}
          className="pb-3"
        />
        <ReadNotice
          error={
            named.error && `Could not read the names of cloud accounts and SSH keys: ${named.error}`
          }
          label="Retry the names"
          onRetry={named.retry}
          className="pb-3"
        />
        {list.page && !changes.length ? <EmptyState>Never changed.</EmptyState> : null}
        <ul aria-label="Values">
          {changes.map(entryOf)}
          {wasDefault ? (
            <Entry
              value={recordedInWords(field, first.previous, { names })}
              from={first.previous === null ? 'Before the first change' : 'Default'}
              held={behind}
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
