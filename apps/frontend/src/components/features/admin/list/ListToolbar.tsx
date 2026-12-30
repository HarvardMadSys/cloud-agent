'use client';

import { useEffect, useRef, type ReactNode } from 'react';
import { Bone } from '@/components/ui/Bone';
import { Button } from '@/components/ui/Button';
import { FilterChip } from '@/components/ui/FilterChip';
import { MenuButton } from '@/components/ui/MenuButton';
import { RefreshButton } from '@/components/ui/RefreshButton';
import type { RowMenuItem } from '@/components/ui/RowMenu';
import { SearchField } from '@/components/ui/SearchField';
import { isComposingText } from '@/lib/keyboardShortcuts';
import { useSearchText } from '@/lib/useSearchText';
import { AppliedFilters, FilterButton } from './FilterPanel';
import { useCountDigits } from './listCounts';
import type { ListFilter } from './listFilters';
import { FOLDS, type ListFold } from './listFolds';
import { useSearchKey } from './listKeyboard';
import { focusListStart, focusLost } from './listFocus';
import { useListWords } from './listWords';

export interface ListSearch {
  value: string;
  onChange: (value: string) => void;
  /** The field's name. */
  label: string;
  /** What it looks in, where that is not its name. */
  placeholder?: string;
  maxLength?: number;
}

export interface ListView<T extends string = string> {
  value: T;
  label: string;
  /** How many rows it has. Null until they are first counted. */
  count?: number | null;
  /** Its rows wait for an administrator. */
  attention?: boolean;
}

export interface ListViews<T extends string = string> {
  /** Names the list, where its views have counts. */
  name?: string;
  items: readonly ListView<T>[];
  /** One that no view has presses none, as when a filter goes across them. */
  current: T | null;
  onChange: (value: T) => void;
}

/** One thing to do with the rows that are ticked. */
export interface ListAction extends Omit<RowMenuItem, 'href'> {
  onSelect: NonNullable<RowMenuItem['onSelect']>;
  /** What the rows wait for, such as Approve. */
  primary?: boolean;
}

/** What can be done with the rows that are ticked. It stands in the bar's place. */
export interface ListSelection {
  count: number;
  /** What became of rows that are no longer ticked. It keeps the bar, also where none are left. */
  note?: string;
  /** The first is always a button. Not shown where none are left. */
  actions: ListAction[];
  /** Other rows are on their way in the place of these. The actions wait, and keep the focus. */
  held?: boolean;
  onClear: () => void;
}

/** The width of a list's search. */
export const LIST_SEARCH =
  'w-72 min-w-40 shrink list-narrow:w-[12.5rem] list-phone:min-w-0 list-phone:flex-1';

/** Beside a control of the list's own, Filter and Refresh, a phone leaves a search no room. */
const SEARCH_LINE = 'list-phone:[&>:first-child]:basis-full';

function Search({ value, onChange, ...field }: ListSearch) {
  const input = useRef<HTMLInputElement>(null);
  const [text, type, searchNow] = useSearchText(value, onChange);
  useSearchKey(input);
  return (
    <SearchField
      {...field}
      ref={input}
      value={text}
      onChange={type}
      onKeyDown={(event) => {
        if (isComposingText(event.nativeEvent)) return;
        if (event.key === 'Enter') searchNow();
        if (event.key !== 'Escape') return;
        event.preventDefault();
        if (text) type('');
        else event.currentTarget.blur();
      }}
      className={LIST_SEARCH}
    />
  );
}

/** How many rows a view has, as wide as the number. Until it is first read it has a bone. */
function Count({
  count,
  attention,
  digits,
}: Pick<ListView, 'count' | 'attention'> & {
  /** How wide the bone is. */
  digits: number;
}) {
  if (count == null)
    return (
      <Bone
        className="inline-block h-2.5 !bg-foreground/10 align-middle"
        style={{ width: `${digits}ch` }}
      />
    );
  return (
    <span className={attention && count > 0 ? 'font-semibold text-status-info' : undefined}>
      {count}
    </span>
  );
}

function Views<T extends string>({ name, items, current, onChange }: ListViews<T>) {
  const words = useListWords();
  const digitsOf = useCountDigits(name, items);
  // Four views with a count, or seven without, do not fit beside the search of a narrow list.
  const wide = items.length > 6 || items.filter((view) => view.count !== undefined).length > 4;
  return (
    <div
      role="group"
      aria-label={words.views}
      className={`flex [scrollbar-width:none] items-center gap-0.5 list-phone:visible list-phone:order-2 list-phone:-mx-4 list-phone:w-[calc(100%+2rem)] list-phone:shrink-0 list-phone:overflow-x-auto list-phone:px-4 ${
        wide
          ? 'list-narrow:visible list-narrow:order-2 list-narrow:-mx-2 list-narrow:w-[calc(100%+1rem)] list-narrow:shrink-0'
          : ''
      }`}
    >
      {items.map(({ value, label, count, attention }) => (
        <FilterChip
          key={value}
          size="bar"
          pressed={value === current}
          count={
            count === undefined ? undefined : (
              <Count count={count} attention={attention} digits={digitsOf(value)} />
            )
          }
          onClick={() => onChange(value)}
          className="shrink-0"
        >
          {label}
        </FilterChip>
      ))}
    </div>
  );
}

/** Shown from the width down at which `FOLDS` hides. */
const UNFOLDS: Record<ListFold, string> = {
  narrow: 'hidden list-narrow:contents',
  phone: 'hidden list-phone:contents',
};

/** A button each, and where they do not fit beside the count and Clear, a menu after the first. */
function Actions({ actions, held }: Pick<ListSelection, 'actions' | 'held'>) {
  const words = useListWords();
  // Four do not fit in a narrow list, which is what a window of 1,024 px has room for.
  const fold = actions.length > 3 ? 'narrow' : 'phone';
  return (
    <>
      {actions.map(({ label, name, title, icon, primary, destructive, disabled, onSelect }, at) => (
        <Button
          key={label}
          look={primary ? 'primary' : 'secondary'}
          size="sm"
          aria-label={name}
          title={title}
          disabled={disabled}
          held={held}
          onClick={(event) => onSelect(event.currentTarget)}
          className={`shrink-0 ${destructive ? '!text-status-error' : ''} ${at > 0 ? FOLDS[fold] : ''}`}
        >
          {icon}
          {label}
        </Button>
      ))}
      {actions.length > 1 ? (
        <span className={UNFOLDS[fold]}>
          <MenuButton label={words.moreActions} items={actions.slice(1)} held={held} />
        </span>
      ) : null}
    </>
  );
}

/**
 * One line over a list: its search, its views, and at the far end what filters and orders it and
 * Refresh. What it is held to stands under it, each with the button that ends it.
 */
export function ListToolbar<T extends string>({
  search,
  find,
  views,
  filters = [],
  onClearFilters,
  end,
  onRefresh,
  refreshing = false,
  selection,
}: {
  search?: ListSearch;
  /** In its place, a search that offers what to hold the list to. Its width is `LIST_SEARCH`. */
  find?: ReactNode;
  views?: ListViews<T>;
  filters?: ListFilter[];
  /** Ends every filter, and the search with them. */
  onClearFilters?: () => void;
  /**
   * Controls of this list alone, before Filter, such as its period. On a phone the search then has
   * a line of its own over them.
   */
  end?: ReactNode;
  onRefresh?: () => void;
  refreshing?: boolean;
  selection?: ListSelection | null;
}) {
  const words = useListWords();
  const selected = selection && (selection.count > 0 || selection.note) ? selection : null;
  const toolbar = useRef<HTMLDivElement>(null);
  const filterButton = useRef<HTMLButtonElement>(null);
  // Clear goes with the bar it is in, and would take the focus with it.
  const cleared = useRef(false);
  useEffect(() => {
    if (!cleared.current || selected) return;
    cleared.current = false;
    if (focusLost()) focusListStart(toolbar.current);
  }, [selected]);
  return (
    <div ref={toolbar} className="flex min-w-0 flex-col gap-2">
      <div className="relative">
        {/* Under the bar for ticked rows it keeps its height, so the table stands still. Views on a
            line of their own stay in view. */}
        <div
          className={`flex min-h-9 items-center gap-2 list-narrow:flex-wrap ${end ? SEARCH_LINE : ''} ${selected ? 'invisible' : ''}`}
        >
          {search ? <Search {...search} /> : find}
          {views ? <Views {...views} /> : null}
          <div
            className={`ml-auto flex shrink-0 items-center gap-1 ${end ? 'list-phone:w-full list-phone:[&>:first-child]:mr-auto' : ''}`}
          >
            {end}
            {filters.some((filter) => filter.field) ? (
              <FilterButton filters={filters} buttonRef={filterButton} />
            ) : null}
            {onRefresh ? (
              <RefreshButton label={words.refresh} busy={refreshing} onClick={onRefresh} />
            ) : null}
          </div>
        </div>
        {selected ? (
          <div
            role="group"
            aria-label={words.selected(selected.count)}
            // The narrowest phone has no room to spare: Clear ends in the page's margin there.
            className="absolute inset-x-0 top-0 flex min-h-9 items-center gap-2 bg-surface max-[374px]:-right-2 max-[374px]:gap-1 max-[374px]:[&_.ui-button]:!px-2"
          >
            <p role="status" className="min-w-0 text-sm font-medium tabular-nums">
              {words.selected(selected.count)}
              {selected.note ? (
                <span className="ml-2 font-normal text-status-warning list-phone:ml-0 list-phone:block list-phone:text-xs">
                  {selected.note}
                </span>
              ) : null}
            </p>
            {selected.count > 0 ? (
              <Actions actions={selected.actions} held={selected.held} />
            ) : null}
            <Button
              look="ghost"
              onClick={() => {
                cleared.current = true;
                selected.onClear();
              }}
              className="ml-auto shrink-0"
            >
              {words.clearSelection}
            </Button>
          </div>
        ) : null}
      </div>
      <AppliedFilters
        filters={filters}
        searching={Boolean(search?.value)}
        onClear={onClearFilters}
        onEmptied={() =>
          (
            filterButton.current ?? toolbar.current?.querySelector<HTMLElement>('input, button')
          )?.focus()
        }
      />
    </div>
  );
}
