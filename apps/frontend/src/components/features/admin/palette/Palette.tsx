'use client';

import Link from 'next/link';
import { useEffect, useId, useRef, useState, type KeyboardEvent, type MouseEvent } from 'react';

import { SectionLink } from '@/components/features/agents/SectionLink';
import { ErrorText } from '@/components/ui/ErrorText';
import { stepTarget } from '@/components/ui/listKeys';
import { MENU_EMPTY } from '@/components/ui/menuStyles';
import { SCROLL_AREA } from '@/components/ui/ScrollArea';
import { hasPrimaryModifier, isComposingText } from '@/lib/keyboardShortcuts';

import { countOf } from '../values/words';
import { PaletteFrame, type PaletteFrameProps } from './PaletteFrame';

export interface PaletteItem {
  href: string;
  label: string;
  /**
   * What it is, or where it stands. It is cut off where the row is narrow, but a trail such as
   * `Sandboxes settings › Limits` is whole under the name there.
   */
  kind?: string;
  /** What state it is in, which is always whole. */
  state?: string;
  /** The former name that the search found it by. */
  former?: string;
  /** One of the pages in the sidebar, whose outline is drawn at the click. */
  page?: boolean;
}

export interface PaletteGroup {
  key: string;
  name: string;
  /** Null until it has answered. */
  items: PaletteItem[] | null;
  /** The way to all of them, where there are more than `items`. */
  more?: PaletteItem;
  /** What is typed begins a name of its first result. */
  named?: boolean;
  /** People, searched on the server. If they are `named`, they go over the groups that are not. */
  people?: boolean;
  /** A newer answer is on its way, which may have more than `items`. */
  reading?: boolean;
  /** What could not be read. `items` are of the answer before, where there was one. */
  failed?: string | null;
}

const isFound = ({ items }: PaletteGroup) => Boolean(items?.length);
/** Whether nothing can be said yet of a group that has found nothing. */
const isAwaited = ({ items, reading, failed }: PaletteGroup) => !failed && (!items || reading);
/** Whether its answer to what is typed is still to come. Other lists are only read again. */
const isAsked = (group: PaletteGroup) => isAwaited(group) && (!group.items || group.people);

interface Row {
  /** The same while it is on screen, wherever it stands. */
  key: string;
  group: string;
  item: PaletteItem;
}

const rowsOf = ({ key, items, more }: PaletteGroup): Row[] =>
  [...(items ?? []), ...(items && more ? [more] : [])].map((item) => ({
    key: `${key} ${item.href}`,
    group: key,
    item,
  }));

/**
 * The groups with results, in the order to draw them. Those that have some as the words are typed
 * stand as given. Each later one goes under them, so that its rows move none that are there. Only
 * people whose name begins with the words go over what merely has them, until the reader has
 * `chosen` a row.
 */
function useArrivalOrder(query: string, groups: PaletteGroup[], chosen: boolean): PaletteGroup[] {
  const found = groups.filter(isFound);
  const [order, setOrder] = useState<{ query: string; keys: string[] }>({ query, keys: [] });
  const before = order.query === query ? order.keys : [];
  const keys = [...before, ...found.map(({ key }) => key).filter((key) => !before.includes(key))];
  const people = chosen ? undefined : found.find((group) => group.people && group.named);
  if (people) {
    const loose = keys.findIndex((key) => found.some((group) => group.key === key && !group.named));
    const now = keys.indexOf(people.key);
    if (loose >= 0 && loose < now) keys.splice(loose, 0, ...keys.splice(now, 1));
  }
  if (order.query !== query || keys.join() !== order.keys.join()) setOrder({ query, keys });
  return keys.flatMap((key) => found.find((group) => group.key === key) ?? []);
}

/** An Enter that waits for the answer to its words, with the keys that were held. */
interface Enter {
  query: string;
  keys: MouseEventInit;
}

/**
 * The rows, and which of them is marked: the first one, until the reader has `chosen` another with
 * the keys or the pointer. It keeps the mark, and with it an Enter to come, when a later answer
 * puts another above it in its own group. An Enter that waits already is for the first row then.
 */
function useMark(query: string, groups: PaletteGroup[]) {
  const [marked, setMarked] = useState({ query, key: '', chosen: false });
  const [enter, setEnter] = useState<Enter | null>(null);
  const isMarked = ({ key }: Row) => marked.query === query && key === marked.key;
  const chosen = marked.chosen && groups.flatMap(rowsOf).some(isMarked);
  const answered = useArrivalOrder(query, groups, chosen);
  const rows = answered.flatMap(rowsOf);
  const index = rows.findIndex(isMarked);
  const isPassed = index > 0 && !chosen && (enter || rows[index].group !== rows[0].group);
  if ((index < 0 || isPassed) && rows.length) {
    setMarked({ query, key: rows[0].key, chosen: false });
  }
  if (enter && (enter.query !== query || chosen)) setEnter(null);
  const choose = (key: string) => setMarked({ query, key, chosen: true });
  return { answered, rows, at: Math.max(0, index), chosen, choose, enter, setEnter };
}

/** Whether the first row is one that no answer to come goes over. */
const staysFirst = (first?: PaletteGroup) => Boolean(first?.named && !isAsked(first));

function clickOn(id: string | undefined, keys: MouseEventInit) {
  const click = new window.MouseEvent('click', { bubbles: true, cancelable: true, ...keys });
  document.getElementById(id ?? '')?.dispatchEvent(click);
}

const ROW =
  'flex min-h-9 scroll-my-8 items-center gap-4 rounded-lg px-2.5 py-1.5 text-sm leading-5 [@media(pointer:coarse)]:min-h-11';

/** Whether a row ends with the way to a setting, as `Sandboxes settings › Limits`. */
const isTrail = ({ kind }: PaletteItem) => Boolean(kind?.includes(' › '));
/** On a phone that stands under the name. */
const TRAIL_ROW =
  'max-[899px]:flex-col max-[899px]:items-stretch max-[899px]:justify-center max-[899px]:gap-0 max-[899px]:[&>:first-child]:flex-none';

/** At the end of a row: what the item is or where it stands, and its state. */
function Standing({ item }: { item: PaletteItem }) {
  const { kind, state } = item;
  if (!kind && !state) return null;
  const isWhole = isTrail(item);
  return (
    <span
      className={`flex shrink-0 whitespace-pre text-xs text-muted ${
        kind ? 'max-w-[55%] flex-wrap justify-end' : ''
      } ${isWhole ? 'max-[899px]:max-w-none max-[899px]:justify-start max-[899px]:whitespace-normal' : ''}`}
    >
      {/* The state goes under it where that leaves less than a few letters. */}
      {kind ? (
        <span
          className={`max-w-max grow basis-[9em] truncate ${isWhole ? 'max-[899px]:overflow-visible max-[899px]:whitespace-normal' : ''}`}
        >
          {kind}
        </span>
      ) : null}
      {state ? <span className="shrink-0">{kind ? ` · ${state}` : state}</span> : null}
    </span>
  );
}

function Option({
  id,
  item,
  marked,
  chosen,
  onMark,
  onClick,
}: {
  id: string;
  item: PaletteItem;
  marked: boolean;
  chosen: boolean;
  onMark: () => void;
  onClick: (event: MouseEvent) => void;
}) {
  const { href, label, former, page } = item;
  const link = {
    id,
    href,
    role: 'option',
    'aria-selected': marked,
    // The keys stay in the field.
    tabIndex: -1,
    // A pointer that rests where rows appear marks none of them.
    onPointerMove: marked && chosen ? undefined : onMark,
    onClick,
    className: `${ROW} ${isTrail(item) ? TRAIL_ROW : ''} ${marked ? 'bg-surface-hover' : ''}`,
    children: (
      <>
        <span className="min-w-0 flex-auto [overflow-wrap:anywhere]">
          {label}
          {former ? (
            <span className="block text-xs leading-4 text-muted"> was {former}</span>
          ) : null}
        </span>
        <Standing item={item} />
      </>
    ),
  };
  return page ? <SectionLink {...link} /> : <Link {...link} prefetch={false} />;
}

const HEADING = 'px-2.5 pb-1 pt-2 text-xs font-medium text-secondary';

/** Under the results: a group without any that is still being read, or what could not be read. */
function Unanswered({ group }: { group: PaletteGroup }) {
  const { name, failed } = group;
  return (
    <div>
      {isFound(group) ? null : <p className={HEADING}>{name}</p>}
      {failed ? (
        <ErrorText className="px-2.5 py-2 text-[13px] leading-5">{failed}</ErrorText>
      ) : (
        <p className={`${ROW} text-[13px] text-muted`}>Searching…</p>
      )}
    </div>
  );
}

/** What a screen reader hears once every group has answered or failed, or as an Enter waits. */
function said(groups: PaletteGroup[], isHeld: boolean): string {
  if (isHeld) return 'Searching…';
  if (groups.some(isAwaited)) return '';
  const count = groups.reduce((sum, { items }) => sum + (items?.length ?? 0), 0);
  const more = groups.flatMap((group) => (isFound(group) && group.more?.label) || []);
  // Some reasons end with a full stop.
  const failures = groups.flatMap(({ failed }) => failed?.replace(/\.$/, '') || []);
  if (!count && !failures.length) return 'Nothing matches.';
  return [countOf(count, 'result'), ...more, ...failures].join('. ');
}

/**
 * The console's search: a field over the groups of what it finds, each row a link. The arrow keys,
 * Home and End move the mark while the field keeps focus. Enter clicks the marked link, so that a
 * page with changes that are not saved asks as it does for any other link. Where an answer to come
 * may put another row first, it waits for that and then clicks the first one.
 */
export function Palette({
  groups,
  follow,
  ...frame
}: PaletteFrameProps & {
  groups: PaletteGroup[];
  /** Goes to an address itself, where the page on screen has a way of its own. */
  follow: (href: string) => boolean;
}) {
  const { query, onClose } = frame;
  const id = useId();
  const { answered, rows, at, chosen, choose, enter, setEnter } = useMark(query, groups);
  const optionId = (key: string) => `${id}-${rows.findIndex((row) => row.key === key)}`;
  const current = rows.length ? `${id}-${at}` : undefined;

  const keyed = useRef(false);
  useEffect(() => {
    if (!keyed.current || !current) return;
    keyed.current = false;
    document.getElementById(current)?.scrollIntoView?.({ block: 'nearest' });
  }, [current]);

  const isHeld = enter !== null && groups.some(isAsked);
  // The one who is meant may be among those who could not be searched.
  const isMissing = groups.some(({ people, failed }) => people && failed);
  useEffect(() => {
    if (!enter || isHeld) return;
    setEnter(null);
    if (!isMissing) clickOn(current, enter.keys);
  }, [enter, setEnter, isHeld, isMissing, current]);

  const press = (event: KeyboardEvent<HTMLInputElement>) => {
    if (isComposingText(event.nativeEvent)) return;
    const { ctrlKey, metaKey, shiftKey, altKey } = event;
    if (event.key === 'Enter') {
      event.preventDefault();
      // With the other of the two keys the browser would open it here, without the page's question.
      const newTab = hasPrimaryModifier(event);
      const keys = { ctrlKey: newTab && ctrlKey, metaKey: newTab && metaKey };
      if (chosen || staysFirst(answered[0]) || !groups.some(isAsked)) clickOn(current, keys);
      else setEnter({ query, keys });
      return;
    }
    const next =
      shiftKey || altKey || ctrlKey || metaKey ? null : stepTarget(event, at, rows.length);
    if (next === null) return;
    event.preventDefault();
    keyed.current = true;
    choose(rows[next].key);
  };

  const click = (href: string) => (event: MouseEvent) => {
    // One that opens a new tab leaves the search as it is.
    if (event.metaKey || event.ctrlKey || event.shiftKey || event.altKey) return;
    if (follow(href)) event.preventDefault();
    onClose();
  };

  const unanswered = groups.filter(
    // While an Enter waits, the field says that it searches.
    (group) => group.failed || (!isHeld && !isFound(group) && isAwaited(group)),
  );
  return (
    <PaletteFrame
      {...frame}
      isWaiting={isHeld}
      input={{
        role: 'combobox',
        'aria-autocomplete': 'list',
        'aria-expanded': rows.length > 0,
        'aria-controls': rows.length ? id : undefined,
        'aria-activedescendant': current,
        onKeyDown: press,
      }}
    >
      <div className={`min-h-0 p-1.5 ${SCROLL_AREA}`}>
        {rows.length ? (
          <div role="listbox" id={id} aria-label="Results">
            {answered.map((group) => (
              <div key={group.key} role="group" aria-labelledby={`${id}-${group.key}`}>
                <p id={`${id}-${group.key}`} className={HEADING}>
                  {group.name}
                </p>
                {rowsOf(group).map(({ key, item }) => (
                  <Option
                    key={key}
                    id={optionId(key)}
                    item={item}
                    marked={key === rows[at].key}
                    chosen={chosen}
                    onMark={() => choose(key)}
                    onClick={click(item.href)}
                  />
                ))}
              </div>
            ))}
          </div>
        ) : null}
        {unanswered.map((group) => (
          <Unanswered key={group.key} group={group} />
        ))}
        {rows.length || unanswered.length || isHeld ? null : (
          <p className={MENU_EMPTY}>Nothing matches.</p>
        )}
      </div>
      <p role="status" className="sr-only">
        {said(groups, isHeld)}
      </p>
    </PaletteFrame>
  );
}
