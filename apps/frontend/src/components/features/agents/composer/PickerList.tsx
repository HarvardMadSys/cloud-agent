'use client';

import { useLayoutEffect, useRef, useState, type KeyboardEvent, type ReactNode } from 'react';
import { useT } from '@/components/providers/LocaleProvider';
import {
  MENU_EMPTY,
  MENU_SCROLL,
  MENU_SEARCH,
  MENU_SEARCH_INPUT,
} from '@/components/ui/menuStyles';
import { SwapFade } from '@/components/ui/SwapFade';
import { PickerOptions } from './PickerOptions';

/** A list longer than this has a search field above it. */
const SEARCH_FROM = 7;

/**
 * The option a search should highlight, so Enter picks what was typed: an exact label, else one
 * that starts with the query, else one that holds it, else any other match. A tie goes to the first
 * row.
 */
function bestMatch(enabled: string[], needle: string, labelOf: (option: string) => string) {
  const rank = (option: string) => {
    const label = labelOf(option).toLocaleLowerCase();
    if (label === needle) return 0;
    if (label.startsWith(needle)) return 1;
    return label.includes(needle) ? 2 : 3;
  };
  let best = enabled[0] ?? '';
  for (const option of enabled) if (rank(option) < rank(best)) best = option;
  return best;
}

function moveActive(
  key: string,
  matches: string[],
  current: string,
  setActive: (value: string) => void,
) {
  const index = matches.indexOf(current);
  const step = key === 'ArrowDown' ? 1 : -1;
  let next = key === 'Home' ? 0 : key === 'End' ? matches.length - 1 : index + step;
  next = Math.max(0, Math.min(matches.length - 1, next));
  setActive(matches[next] ?? '');
}

function typeAhead(
  key: string,
  options: string[],
  optionLabels: Record<string, string>,
  typeahead: { current: { text: string; at: number } },
  setActive: (value: string) => void,
) {
  const now = Date.now();
  const text = (now - typeahead.current.at < 500 ? typeahead.current.text : '') + key;
  typeahead.current = { text, at: now };
  const match = options.find((option) =>
    (optionLabels[option] ?? option).toLocaleLowerCase().startsWith(text.toLocaleLowerCase()),
  );
  if (match) setActive(match);
}

function typesCharacter(event: KeyboardEvent) {
  return event.key.length === 1 && !event.metaKey && !event.ctrlKey && !event.altKey;
}

/**
 * Escape and Tab close a popup list; `true` when the key did. The popup is portalled, so Tab
 * resumes tab order from its trigger.
 */
function closesPopup(event: KeyboardEvent, close: (() => void) | undefined): boolean {
  if (!close || (event.key !== 'Escape' && event.key !== 'Tab')) return false;
  if (event.key === 'Escape') {
    event.preventDefault();
    event.stopPropagation();
  }
  close();
  return true;
}

function movesActive(key: string, inSearch: boolean): boolean {
  return (
    key === 'ArrowDown' || key === 'ArrowUp' || (!inSearch && (key === 'Home' || key === 'End'))
  );
}

/**
 * The list's keyboard contract. In the search field, keys type; on the list, Space chooses, Home
 * and End move, and a character jumps to a row that starts with it. A list inside a panel (no
 * `close`) leaves Escape and Tab to the panel.
 */
function listKeyDown(
  event: KeyboardEvent,
  {
    inSearch,
    matches,
    current,
    choose,
    close,
    setActive,
    typeahead,
  }: {
    inSearch: boolean;
    matches: string[];
    current: string;
    choose: (value: string) => void;
    close?: () => void;
    setActive: (value: string) => void;
    typeahead: (key: string) => void;
  },
) {
  if (event.nativeEvent.isComposing || event.nativeEvent.keyCode === 229) return;
  if (closesPopup(event, close)) return;
  if (event.key === 'Enter' || (event.key === ' ' && !inSearch)) {
    event.preventDefault();
    event.stopPropagation();
    if (matches.length) choose(current);
  } else if (movesActive(event.key, inSearch)) {
    event.preventDefault();
    moveActive(event.key, matches, current, setActive);
  } else if (!inSearch && typesCharacter(event)) {
    event.preventDefault();
    typeahead(event.key);
  }
}

/** Bring a row, or the note under the rows, into view, scrolling only `scroller`. */
function reveal(scroller: HTMLElement | null, targetId: string | undefined) {
  if (!targetId || !scroller) return;
  const target = document.getElementById(targetId);
  if (!target) return;
  const bounds = target.getBoundingClientRect();
  const viewport = scroller.getBoundingClientRect();
  if (bounds.top < viewport.top) scroller.scrollTop -= viewport.top - bounds.top;
  else if (bounds.bottom > viewport.bottom) scroller.scrollTop += bounds.bottom - viewport.bottom;
}

/** Whether a key takes the highlight to the list's last option, or holds it there. */
function reachesEnd(key: string, inSearch: boolean, enabled: string[], current: string): boolean {
  if (key === 'End') return !inSearch;
  return key === 'ArrowDown' && enabled.indexOf(current) >= enabled.length - 2;
}

export interface PickerListProps {
  /** Every row's id starts with it. */
  id: string;
  label: string;
  value: string;
  options: string[];
  optionLabels?: Record<string, string>;
  /** A second, quieter line under an option's label, which describes it. */
  optionNotes?: Record<string, string>;
  /** A line of figures under an option, such as a model's context size and prices. */
  optionFacts?: Record<string, string>;
  /** What those figures are, under the last row while a row shows any. */
  factsNote?: string;
  /** A word or two at the end of an option's row, such as "Recommended". */
  optionTags?: Record<string, string>;
  /** The group each option belongs to, by its label. Options of one group must be consecutive. */
  optionGroups?: Record<string, string>;
  /** A short state beside a group's label, such as "Sign in to use", by that label. */
  groupTags?: Record<string, string>;
  /** What a group's label and rows say on hover and to assistive technology. Not drawn. */
  groupNotes?: Record<string, string>;
  /** Options that are listed but cannot be chosen; the keyboard passes over them. */
  disabledOptions?: string[];
  onChoose: (option: string) => void;
  /** A popup's own close: Escape and Tab call it. A list in a panel leaves them to the panel. */
  close?: () => void;
  /** Once true, the search field takes focus, or the list where it has none. */
  focusNow: boolean;
  /** Changes when the surrounding popup is placed or resized, to bring the active row into view. */
  layout?: unknown;
  /**
   * Whose options these are, where the owner can change that while the list is
   * open: the list then fades into the new one.
   */
  of?: string;
  /** Under the list, in the same scrolling area. */
  children?: ReactNode;
}

/**
 * A list to choose one option from, with a search field above it once it is long. Focus stays in
 * the search field, or on the list where it has none, while the keyboard moves a highlight (`aria-
 * activedescendant`).
 */
export function PickerList({
  id,
  label,
  value,
  options,
  optionLabels = {},
  optionNotes = {},
  optionFacts = {},
  factsNote,
  optionTags = {},
  optionGroups = {},
  groupTags = {},
  groupNotes = {},
  disabledOptions = [],
  onChoose,
  close,
  focusNow,
  layout,
  of = '',
  children,
}: PickerListProps) {
  const t = useT();
  const searchField = useRef<HTMLInputElement>(null);
  const list = useRef<HTMLDivElement>(null);
  const scroller = useRef<HTMLDivElement>(null);
  const typeahead = useRef({ text: '', at: 0 });
  const [query, setQuery] = useState('');
  const [active, setActive] = useState(value);
  // Once shown, the search field stays while there is something to search, so a
  // shorter list taking a long one's place does not move up into its room.
  const searched = useRef(false);
  const searchable = options.length > (searched.current ? 0 : SEARCH_FROM);
  useLayoutEffect(() => {
    if (searchable) searched.current = true;
  }, [searchable]);
  const needle = query.trim().toLocaleLowerCase();
  // Its figures are not searched, since every row of them holds the same words.
  const matches = options.filter((option) =>
    [optionLabels[option] ?? option, optionGroups[option], optionNotes[option], optionTags[option]]
      .join('\n')
      .toLocaleLowerCase()
      .includes(needle),
  );
  const enabled = matches.filter((option) => !disabledOptions.includes(option));
  const current = enabled.includes(active)
    ? active
    : bestMatch(enabled, needle, (option) => optionLabels[option] ?? option);
  const explained = factsNote && matches.some((option) => optionFacts[option]);
  const noteId = explained ? `${id}-facts-note` : undefined;
  const activeId = enabled.length ? `${id}-option-${matches.indexOf(current)}` : undefined;

  useLayoutEffect(() => {
    // A hidden popup cannot take focus; focus only once it is placed.
    if (!focusNow) return;
    (searchField.current ?? list.current)?.focus();
  }, [focusNow]);

  useLayoutEffect(() => {
    reveal(scroller.current, activeId);
  }, [activeId, current, layout]);

  function choose(option: string) {
    if (disabledOptions.includes(option)) return;
    onChoose(option);
  }

  function onKeyDown(event: KeyboardEvent) {
    // A control drawn under the list, such as an Add button, keeps its own keys.
    if (event.target !== list.current && event.target !== searchField.current) return;
    const inSearch = event.target === searchField.current;
    if (reachesEnd(event.key, inSearch, enabled, current)) reveal(scroller.current, noteId);
    listKeyDown(event, {
      inSearch,
      matches: enabled,
      current,
      choose,
      close,
      setActive,
      typeahead: (key) =>
        typeAhead(
          key,
          options.filter((option) => !disabledOptions.includes(option)),
          optionLabels,
          typeahead,
          setActive,
        ),
    });
  }

  return (
    <div className="relative flex min-h-0 flex-1 flex-col" onKeyDown={onKeyDown}>
      {searchable ? (
        // A popup draws its label above the field. A list in a panel has nothing
        // there, so its field keeps the inset it has at its sides.
        <div className={`${MENU_SEARCH} ${close ? '!my-0' : '!mb-0'}`}>
          <svg
            aria-hidden
            viewBox="0 0 20 20"
            fill="none"
            stroke="currentColor"
            strokeWidth={1.6}
            className="h-3.5 w-3.5 shrink-0 text-muted"
          >
            <circle cx="8.5" cy="8.5" r="5.5" />
            <path strokeLinecap="round" d="m13 13 4 4" />
          </svg>
          <input
            ref={searchField}
            role="combobox"
            aria-label={t('picker.search')}
            aria-expanded="true"
            aria-controls={`${id}-list`}
            aria-autocomplete="list"
            aria-activedescendant={activeId}
            aria-describedby={noteId}
            autoComplete="off"
            spellCheck={false}
            placeholder={t('picker.search')}
            value={query}
            onChange={(event) => {
              setQuery(event.target.value);
              setActive('');
            }}
            className={`${MENU_SEARCH_INPUT} h-9`}
          />
        </div>
      ) : null}
      <div ref={scroller} className={MENU_SCROLL}>
        <div
          ref={list}
          id={`${id}-list`}
          role="listbox"
          aria-label={label}
          // With a search field, focus stays in it, and it names the highlight.
          tabIndex={searchable ? undefined : options.length ? 0 : -1}
          aria-activedescendant={searchable ? undefined : activeId}
          aria-describedby={searchable ? undefined : noteId}
          onFocus={() => reveal(scroller.current, activeId)}
          className="rounded-lg outline-none focus-visible:ring-2 focus-visible:ring-inset focus-visible:ring-focus"
        >
          <PickerOptions
            id={id}
            options={matches}
            value={value}
            current={current}
            disabledOptions={disabledOptions}
            optionLabels={optionLabels}
            optionNotes={optionNotes}
            optionFacts={optionFacts}
            optionTags={optionTags}
            optionGroups={optionGroups}
            groupTags={groupTags}
            groupNotes={groupNotes}
            onHover={setActive}
            onChoose={choose}
          />
        </div>
        {!matches.length && options.length ? (
          <p role="status" className={MENU_EMPTY}>
            {t('picker.noResults')}
          </p>
        ) : null}
        {noteId ? (
          <p
            id={noteId}
            className="mt-1 border-t border-border px-2.5 pb-1 pt-2 text-[12px] leading-4 text-secondary"
          >
            {factsNote}
          </p>
        ) : null}
        {children}
      </div>
      <SwapFade on={of} target={scroller} fast />
    </div>
  );
}
