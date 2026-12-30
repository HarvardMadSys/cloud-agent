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
  /** What it is, or where it stands. */
  kind?: string;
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
  /** A newer answer is on its way, which may have more than `items`. */
  reading?: boolean;
  /** What could not be read. `items` are of the answer before, where there was one. */
  failed?: string | null;
}

const isFound = ({ items }: PaletteGroup) => Boolean(items?.length);
/** Whether nothing can be said yet of a group that has found nothing. */
const isAwaited = ({ items, reading, failed }: PaletteGroup) => !failed && (!items || reading);

interface Row {
  /** The same while it is on screen, wherever it stands. */
  key: string;
  item: PaletteItem;
}

const rowsOf = ({ key, items }: PaletteGroup): Row[] =>
  (items ?? []).map((item) => ({ key: `${key} ${item.href}`, item }));

/**
 * The groups with results, in the order to draw them. Those that have some as the words are typed
 * stand as given. Each later one goes under them, so that its rows move none that are there.
 */
function useArrivalOrder(query: string, groups: PaletteGroup[]): PaletteGroup[] {
  const found = groups.filter(isFound);
  const [order, setOrder] = useState({ query, keys: found.map(({ key }) => key) });
  const before = order.query === query ? order.keys : [];
  const keys = [...before, ...found.map(({ key }) => key).filter((key) => !before.includes(key))];
  if (order.query !== query || keys.length !== order.keys.length) setOrder({ query, keys });
  return keys.flatMap((key) => found.find((group) => group.key === key) ?? []);
}

const ROW =
  'flex min-h-9 scroll-my-8 items-center gap-4 rounded-lg px-2.5 py-1.5 text-sm leading-5 [@media(pointer:coarse)]:min-h-11';

function Option({
  id,
  item,
  marked,
  onMark,
  onClick,
}: {
  id: string;
  item: PaletteItem;
  marked: boolean;
  onMark: () => void;
  onClick: (event: MouseEvent) => void;
}) {
  const { href, label, kind, former, page } = item;
  const link = {
    id,
    href,
    role: 'option',
    'aria-selected': marked,
    // The keys stay in the field.
    tabIndex: -1,
    // A pointer that rests where rows appear marks none of them.
    onPointerMove: marked ? undefined : onMark,
    onClick,
    className: `${ROW} ${marked ? 'bg-surface-hover' : ''}`,
    children: (
      <>
        <span className="min-w-0 flex-auto [overflow-wrap:anywhere]">
          {label}
          {former ? (
            <span className="block text-xs leading-4 text-muted"> was {former}</span>
          ) : null}
        </span>
        {kind ? (
          <span className="max-w-[55%] shrink-0 truncate text-xs text-muted">{kind}</span>
        ) : null}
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

/** What a screen reader hears once every group has answered or failed. */
function said(groups: PaletteGroup[], count: number): string {
  if (groups.some(isAwaited)) return '';
  const failures = groups.flatMap(({ failed }) => failed ?? []);
  if (!count && !failures.length) return 'Nothing matches.';
  return [countOf(count, 'result'), ...failures].join('. ');
}

/**
 * The console's search: a field over the groups of what it finds, each row a link. The arrow keys,
 * Home and End move the mark while the field keeps focus. Enter clicks the marked link, so that a
 * page with changes that are not saved asks as it does for any other link.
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
  const answered = useArrivalOrder(query, groups);
  const rows = answered.flatMap(rowsOf);
  const [marked, setMarked] = useState({ query, key: '' });
  const index = rows.findIndex(({ key }) => marked.query === query && key === marked.key);
  const at = Math.max(0, index);
  // The first one keeps the mark, and with it the Enter, when a later answer puts another above it.
  if (index < 0 && rows.length) setMarked({ query, key: rows[0].key });
  const optionId = (key: string) => `${id}-${rows.findIndex((row) => row.key === key)}`;
  const current = rows.length ? `${id}-${at}` : undefined;

  const keyed = useRef(false);
  useEffect(() => {
    if (!keyed.current || !current) return;
    keyed.current = false;
    document.getElementById(current)?.scrollIntoView?.({ block: 'nearest' });
  }, [current]);

  const press = (event: KeyboardEvent<HTMLInputElement>) => {
    if (isComposingText(event.nativeEvent)) return;
    const { ctrlKey, metaKey, shiftKey, altKey } = event;
    if (event.key === 'Enter') {
      event.preventDefault();
      // With the other of the two keys the browser would open it here, without the page's question.
      const newTab = hasPrimaryModifier(event);
      const click = new window.MouseEvent('click', {
        bubbles: true,
        cancelable: true,
        ctrlKey: newTab && ctrlKey,
        metaKey: newTab && metaKey,
      });
      document.getElementById(current ?? '')?.dispatchEvent(click);
      return;
    }
    const next =
      shiftKey || altKey || ctrlKey || metaKey ? null : stepTarget(event, at, rows.length);
    if (next === null) return;
    event.preventDefault();
    keyed.current = true;
    setMarked({ query, key: rows[next].key });
  };

  const click = (href: string) => (event: MouseEvent) => {
    // One that opens a new tab leaves the search as it is.
    if (event.metaKey || event.ctrlKey || event.shiftKey || event.altKey) return;
    if (follow(href)) event.preventDefault();
    onClose();
  };

  const unanswered = groups.filter(
    (group) => group.failed || (!isFound(group) && isAwaited(group)),
  );
  return (
    <PaletteFrame
      {...frame}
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
                    onMark={() => setMarked({ query, key })}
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
        {rows.length || unanswered.length ? null : <p className={MENU_EMPTY}>Nothing matches.</p>}
      </div>
      <p role="status" className="sr-only">
        {said(groups, rows.length)}
      </p>
    </PaletteFrame>
  );
}
