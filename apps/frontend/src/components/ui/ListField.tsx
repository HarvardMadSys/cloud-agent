'use client';

import {
  useLayoutEffect,
  useRef,
  useState,
  type ClipboardEvent,
  type DragEvent,
  type KeyboardEvent,
  type RefObject,
} from 'react';

import { announce } from '@/lib/announce';
import { isComposingText } from '@/lib/keyboardShortcuts';
import { CloseIcon } from './icons';

/** What the end of an entry keeps when its middle is cut. */
const TAIL = 10;

/** What sets entries apart in a text, so none holds a space. */
const APART = /[\s,;]+/;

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

/** Where the focus goes once the entries are drawn: an entry, or the input past the last. */
function useFocusAfter(input: RefObject<HTMLInputElement>) {
  const list = useRef<HTMLUListElement>(null);
  const wanted = useRef<number | null>(null);
  const focus = (index: number) => {
    const buttons = list.current?.querySelectorAll<HTMLElement>('button') ?? [];
    (buttons[index] ?? input.current)?.focus();
  };
  useLayoutEffect(() => {
    if (wanted.current === null) return;
    focus(wanted.current);
    wanted.current = null;
  });
  return { list, focus, focusAfter: (index: number) => (wanted.current = index) };
}

/**
 * Entries that are added and removed one at a time, so that nobody types what sets them apart.
 *
 * Enter, a comma and leaving the field add what is typed; pasted text adds each of its parts. The
 * remove buttons are reached with the left arrow from the start of the input, so the field is one
 * stop for Tab. Where the order matters an entry is dragged, or moved with Alt and an arrow.
 */
export function ListField({
  entries,
  onChange,
  label,
  ordered = false,
  placeholder = 'Add',
  ...input
}: {
  entries: readonly string[];
  onChange: (entries: string[]) => void;
  /** What the entries are, for the names of the list and its input. */
  label: string;
  /** Their order means something, so it can be changed. */
  ordered?: boolean;
  /** In the empty input, such as "Not set" where there are no entries. */
  placeholder?: string;
  id?: string;
  'aria-describedby'?: string;
  'aria-invalid'?: boolean;
}) {
  const [typed, setTyped] = useState('');
  const field = useRef<HTMLInputElement>(null);
  /** The entry that is dragged, by where it is now, and the order before. */
  const dragged = useRef<{ at: number; before: readonly string[] } | null>(null);
  const { list, focus, focusAfter } = useFocusAfter(field);

  const add = (text: string) => {
    const fresh = [...new Set(text.split(APART))].filter((part) => part && !entries.includes(part));
    setTyped('');
    if (!fresh.length) return;
    onChange([...entries, ...fresh]);
    announce(`${fresh.join(', ')} added`);
  };

  const remove = (index: number, next: number) => {
    focusAfter(next);
    onChange(entries.filter((_, at) => at !== index));
    announce(`${entries[index]} removed`);
  };

  const move = (from: number, to: number) => {
    if (to < 0 || to >= entries.length) return;
    focusAfter(to);
    onChange(moved(entries, from, to));
    announce(`${entries[from]}, ${to + 1} of ${entries.length}`);
  };

  const typing = (event: KeyboardEvent<HTMLInputElement>) => {
    if (isComposingText(event.nativeEvent)) return;
    if (event.key === 'Enter' || event.key === ',') {
      event.preventDefault();
      add(typed);
    } else if (event.key === 'Backspace' && !typed && entries.length) {
      event.preventDefault();
      remove(entries.length - 1, entries.length);
    } else if (event.key === 'ArrowLeft' && entries.length && !event.altKey) {
      const { selectionStart, selectionEnd } = event.currentTarget;
      if (selectionStart !== 0 || selectionEnd !== 0) return;
      event.preventDefault();
      focus(entries.length - 1);
    }
  };

  const pasting = (event: ClipboardEvent<HTMLInputElement>) => {
    const text = event.clipboardData.getData('text').trim();
    if (!APART.test(text)) return;
    event.preventDefault();
    add(`${typed} ${text}`);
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

  return (
    // A press beside the entries is one on the input, as in any text field.
    <div
      onMouseDown={(event) => {
        if (event.target !== event.currentTarget && event.target !== list.current) return;
        event.preventDefault();
        field.current?.focus();
      }}
      onDragOver={take}
      onDrop={take}
      className="ui-input ui-input-around flex w-full min-w-0 cursor-text flex-wrap items-center gap-1 !p-[3px]"
    >
      <ul ref={list} aria-label={label} className="contents">
        {entries.map((entry, index) => (
          <li
            key={entry}
            {...drag(index)}
            className={`inline-flex h-6 min-w-0 max-w-full items-center gap-0.5 rounded-[6px] bg-surface-raised pl-2 pr-0.5 text-[13px] text-foreground ring-1 ring-inset ring-border [@media(pointer:coarse)]:h-9 ${ordered ? 'cursor-grab active:cursor-grabbing' : 'cursor-default'}`}
          >
            <EntryText text={entry} />
            <button
              type="button"
              tabIndex={-1}
              aria-label={`Remove ${entry}`}
              aria-keyshortcuts={ordered ? 'Alt+ArrowLeft Alt+ArrowRight' : undefined}
              onClick={() => remove(index, index)}
              onKeyDown={(event) => onEntry(event, index)}
              className="ui-focus-ring grid h-[18px] w-[18px] shrink-0 place-items-center rounded text-muted hover:bg-surface-hover hover:text-foreground [@media(pointer:coarse)]:h-9 [@media(pointer:coarse)]:w-9"
            >
              <CloseIcon size={10} />
            </button>
          </li>
        ))}
      </ul>
      <input
        {...input}
        ref={field}
        type="text"
        autoComplete="off"
        autoCapitalize="off"
        spellCheck={false}
        value={typed}
        placeholder={placeholder}
        onChange={(event) => setTyped(event.target.value)}
        onKeyDown={typing}
        onPaste={pasting}
        onBlur={() => add(typed)}
        className="h-6 min-w-[90px] flex-1 bg-transparent px-1.5 text-base outline-none md:text-sm placeholder:text-muted [@media(pointer:coarse)]:h-9"
      />
    </div>
  );
}
