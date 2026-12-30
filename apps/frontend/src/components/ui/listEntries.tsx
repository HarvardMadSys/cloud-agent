'use client';

import {
  useLayoutEffect,
  useRef,
  type DragEvent,
  type KeyboardEvent,
  type MouseEvent,
  type ReactNode,
  type RefObject,
} from 'react';

import { announce } from '@/lib/announce';
import { CloseIcon } from './icons';

/** What the end of an entry keeps when its middle is cut. */
const TAIL = 10;

function moved(entries: readonly string[], from: number, to: number): string[] {
  const next = [...entries];
  next.splice(to, 0, ...next.splice(from, 1));
  return next;
}

/** `text`, cut in the middle where it is longer than its room, with all of it in the title. */
function EntryText({ text }: { text: string }) {
  return (
    <span title={text} className="flex min-w-0 whitespace-pre">
      <span className="min-w-0 truncate">{text.slice(0, -TAIL)}</span>
      <span className="shrink-0">{text.slice(-TAIL)}</span>
    </span>
  );
}

/** Where the focus goes once the entries are drawn: an entry, or `after`, past the last. */
function useFocusAfter(after: RefObject<HTMLElement>) {
  const list = useRef<HTMLUListElement>(null);
  const wanted = useRef<number | null>(null);
  const focus = (index: number) => {
    const buttons = list.current?.querySelectorAll<HTMLElement>('button') ?? [];
    (buttons[index] ?? after.current)?.focus();
  };
  useLayoutEffect(() => {
    if (wanted.current === null) return;
    focus(wanted.current);
    wanted.current = null;
  });
  return { list, focus, focusAfter: (index: number) => (wanted.current = index) };
}

export interface EntriesProps {
  entries: readonly string[];
  onChange: (entries: string[]) => void;
  /** What the entries are, for the names of the list and of what adds to it. */
  label: string;
  /** Their order means something, so it can be changed. */
  ordered?: boolean;
}

/**
 * The entries of a list, each with a button that removes it, in a box with `after`, the control
 * that adds one. The left arrow leads from there to the buttons, so the whole is one stop for Tab.
 * Where the order matters an entry is dragged, or moved with Alt and an arrow.
 */
export function useEntries({
  entries,
  onChange,
  label,
  ordered = false,
  after,
  textOf = (entry) => entry,
}: EntriesProps & {
  after: RefObject<HTMLElement>;
  /** An entry as it is shown. */
  textOf?: (entry: string) => string;
}) {
  /** The entry that is dragged, by where it is now, and the order before. */
  const dragged = useRef<{ at: number; before: readonly string[] } | null>(null);
  const { list, focus, focusAfter } = useFocusAfter(after);

  const remove = (index: number, next: number) => {
    focusAfter(next);
    onChange(entries.filter((_, at) => at !== index));
    announce(`${textOf(entries[index])} removed`);
  };

  const move = (from: number, to: number) => {
    if (to < 0 || to >= entries.length) return;
    focusAfter(to);
    onChange(moved(entries, from, to));
    announce(`${textOf(entries[from])}, ${to + 1} of ${entries.length}`);
  };

  const onEntry = (event: KeyboardEvent<HTMLButtonElement>, index: number) => {
    const step = event.key === 'ArrowLeft' ? -1 : event.key === 'ArrowRight' ? 1 : 0;
    if (step && event.altKey && ordered) {
      event.preventDefault();
      move(index, index + step);
    } else if (step && !event.altKey) {
      event.preventDefault();
      focus(Math.max(0, index + step));
    } else if (event.key === 'Delete' || event.key === 'Backspace') {
      event.preventDefault();
      // The next entry takes its place; the one before does where it was the last.
      remove(index, index === entries.length - 1 ? Math.max(0, index - 1) : index);
    }
  };

  const drag = (index: number) =>
    ordered && {
      draggable: true,
      onDragStart: (event: DragEvent) => {
        dragged.current = { at: index, before: entries };
        event.dataTransfer.effectAllowed = 'move';
        event.dataTransfer.setData('text/plain', entries[index]);
      },
      onDragEnter: () => {
        if (!dragged.current || dragged.current.at === index) return;
        onChange(moved(entries, dragged.current.at, index));
        dragged.current.at = index;
      },
      onDragEnd: (event: DragEvent) => {
        const { at, before } = dragged.current ?? { at: index, before: entries };
        dragged.current = null;
        // Given up with Escape, or let go outside the field.
        if (event.dataTransfer.dropEffect === 'none' && before[at] !== entries[at])
          onChange([...before]);
      },
    };
  /** The whole field takes what is dragged in it. */
  const take = (event: DragEvent) => {
    if (dragged.current) event.preventDefault();
  };

  /** The keys of `after`, while nothing is typed before its caret. */
  const onAdderKey = (event: KeyboardEvent<HTMLElement>) => {
    if (!entries.length) return;
    if (event.key === 'Backspace') remove(entries.length - 1, entries.length);
    else if (event.key === 'ArrowLeft' && !event.altKey) focus(entries.length - 1);
    else return;
    event.preventDefault();
  };

  const box = (adder: ReactNode) => (
    // A press beside the entries is one on the control that adds, as in any text field.
    <div
      onMouseDown={(event: MouseEvent) => {
        if (event.target !== event.currentTarget && event.target !== list.current) return;
        event.preventDefault();
        after.current?.focus();
      }}
      onDragOver={take}
      onDrop={take}
      className="ui-input ui-input-around flex w-full min-w-0 cursor-text flex-wrap items-center gap-1 !p-[3px] [@media(pointer:coarse)]:gap-2"
    >
      <ul ref={list} aria-label={label} className="contents">
        {entries.map((entry, index) => (
          <li
            key={entry}
            {...drag(index)}
            className={`inline-flex h-6 min-w-0 max-w-full items-center gap-0.5 rounded-[6px] bg-surface-raised pl-2 pr-0.5 text-[13px] text-foreground ring-1 ring-inset ring-border [@media(pointer:coarse)]:h-9 ${ordered ? 'cursor-grab active:cursor-grabbing' : 'cursor-default'}`}
          >
            <EntryText text={textOf(entry)} />
            <button
              type="button"
              tabIndex={-1}
              aria-label={`Remove ${textOf(entry)}`}
              aria-keyshortcuts={ordered ? 'Alt+ArrowLeft Alt+ArrowRight' : undefined}
              onClick={() => remove(index, index)}
              onKeyDown={(event) => onEntry(event, index)}
              className="ui-focus-ring grid h-[18px] w-[18px] shrink-0 place-items-center rounded text-muted hover:bg-surface-hover hover:text-foreground [@media(pointer:coarse)]:relative [@media(pointer:coarse)]:h-9 [@media(pointer:coarse)]:w-9 [@media(pointer:coarse)]:after:absolute [@media(pointer:coarse)]:after:-inset-1"
            >
              <CloseIcon size={10} />
            </button>
          </li>
        ))}
      </ul>
      {adder}
    </div>
  );
  return { box, onAdderKey };
}
