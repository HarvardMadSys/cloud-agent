import { useId, useState, type ReactNode, type RefObject } from 'react';
import { useT } from '@/components/providers';
import { moveFocusAmong } from '@/components/ui/listKeys';
import { SIDEBAR_SECTION_LABEL } from './SidebarBrand';
import { visibleRows } from './sidebarListRows';
import type { TreeRow } from './sidebarTree';
import {
  ListStatus,
  TaskRow,
  reconcileSidebarPins,
  type RowActions,
  type SidebarPinUpdate,
  type SidebarReorderProps,
} from './SidebarRows';
import type { useConversationList, SidebarConversation } from './useConversationList';
import type { ForkOptions } from './useForkTree';

type List = ReturnType<typeof useConversationList>;

/** A part of the list, under a heading of its own where it has a `title`. */
function Section({
  title,
  phone,
  children,
}: {
  title: string | null;
  phone?: boolean;
  children: ReactNode;
}) {
  const id = useId();
  return (
    <section aria-labelledby={title ? id : undefined} className={phone ? '' : 'mt-2'}>
      {title ? (
        <h2
          id={id}
          className={
            phone
              ? 'px-2 pb-1 pt-3.5 text-[13px] font-medium leading-[18px] text-accent'
              : `${SIDEBAR_SECTION_LABEL} flex min-h-8 items-center px-2`
          }
        >
          {title}
        </h2>
      ) : null}
      <div className="space-y-px">{children}</div>
    </section>
  );
}

/** Over the other rows of a phone's list: what the reader is asked for (`useForYou`). */
export function TasksForYou({
  rows,
  below,
  actions,
}: {
  rows: SidebarConversation[];
  /** The rows of the list below that are in this one too; without them, all are. */
  below?: SidebarConversation[];
  actions: RowActions;
}) {
  const t = useT();
  if (!rows.length) return null;
  return (
    <Section title={t('sidebar.forYou')} phone>
      {rows.map((row) => (
        <TaskRow key={row.key} row={row} flat copy={below?.includes(row) ?? true} {...actions} />
      ))}
    </Section>
  );
}

const PINNED_STEP = 15;

export function PinnedTasks({
  list,
  rows,
  shown,
  searching,
  actions,
  reorder,
}: {
  list: List;
  rows: SidebarConversation[];
  /** The list is on screen; put away, it draws no rows. */
  shown: boolean;
  /** What a search finds is in its place, which leaves it as long as it was. */
  searching: boolean;
  actions: RowActions;
  reorder: (row: SidebarConversation) => SidebarReorderProps;
}) {
  const t = useT();
  const [most, setMost] = useState(PINNED_STEP);
  if (searching || (!rows.length && !list.error)) return null;
  const selected = rows.findIndex((row) => row.key === actions.activeKey);
  const visible = rows.slice(0, Math.max(most, selected + 1));
  return (
    <Section title={t('sidebar.pinned')} phone={actions.phone}>
      {(shown ? visible : []).map((row) => (
        <TaskRow key={row.key} row={row} flat {...actions} reorderProps={reorder(row)} />
      ))}
      <ListStatus
        loading={list.showLoading}
        error={list.error}
        empty={false}
        more={rows.length > visible.length || Boolean(list.cursor)}
        onMore={() => {
          setMost((value) => value + PINNED_STEP);
          if (rows.length <= visible.length + PINNED_STEP) list.loadMore();
        }}
        onRetry={list.reload}
      />
    </Section>
  );
}

/** Every task in one list. */
export function FlatTasks({
  list,
  tree,
  empty,
  under,
  forks,
  actions,
  reorder,
}: {
  list: List;
  tree: TreeRow[];
  /** There is no task, here or in a section above. */
  empty: boolean;
  /** Other sections are over it. */
  under: boolean;
  forks: ForkOptions;
  actions: RowActions;
  reorder: (entry: TreeRow) => SidebarReorderProps;
}) {
  const t = useT();
  const rows = (
    <>
      {tree.map((entry) => (
        <TaskRow
          key={entry.row.key}
          row={entry.row}
          tree={entry}
          forks={forks}
          flat
          {...actions}
          reorderProps={reorder(entry)}
        />
      ))}
      <ListStatus
        loading={list.showLoading}
        error={list.error}
        empty={empty}
        more={Boolean(list.cursor)}
        onMore={list.loadMore}
        onRetry={list.reload}
      />
    </>
  );
  if (!actions.phone) return <div className="space-y-px">{rows}</div>;
  // One section with and without its heading, so that its rows stay the same ones.
  return (
    <Section title={under && tree.length ? t('sidebar.latest') : null} phone>
      {rows}
    </Section>
  );
}

export function SearchResults({
  search,
  query,
  settled,
  shown,
  hiddenThreads,
  pinUpdates,
  actions,
  field,
  resultList,
  onClose,
}: {
  search: List;
  query: string;
  /** What was typed is what was searched for. */
  settled: boolean;
  shown: boolean;
  hiddenThreads: ReadonlySet<string>;
  pinUpdates: ReadonlyMap<string, SidebarPinUpdate>;
  actions: RowActions;
  field: RefObject<HTMLInputElement>;
  resultList: RefObject<HTMLDivElement>;
  onClose: () => void;
}) {
  const found = reconcileSidebarPins(search.rows, pinUpdates, search.loadedRefresh);
  const rows = shown && settled ? visibleRows(found, hiddenThreads) : [];
  return (
    <div
      ref={resultList}
      onKeyDown={(event) => {
        if (event.key === 'Escape') {
          event.preventDefault();
          event.stopPropagation();
          onClose();
          // A phone's list has no search button that could take the focus.
          if (actions.phone) document.querySelector<HTMLElement>('[data-list-start]')?.focus();
          return;
        }
        moveFocusAmong(
          event,
          event.currentTarget.querySelectorAll<HTMLElement>('[data-search-result]'),
          { field: field.current },
        );
      }}
    >
      {rows.map((row) => (
        <TaskRow key={row.key} row={row} flat search query={query} {...actions} />
      ))}
      <ListStatus
        loading={search.showLoading || !settled}
        error={search.error}
        empty={!search.rows.length}
        more={Boolean(search.cursor)}
        onMore={search.loadMore}
        onRetry={search.reload}
        search
      />
    </div>
  );
}
