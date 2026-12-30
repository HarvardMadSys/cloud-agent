'use client';

import {
  useId,
  useRef,
  type ClipboardEvent,
  type DragEvent,
  type ReactNode,
  type SyntheticEvent,
} from 'react';
import { useT } from '@/components/providers';
import { Button } from '@/components/ui/Button';

const LINE_BREAK = /\r\n?|\n/g;
/** A plain value grows to this many lines, and scrolls from there. */
const MAX_LINES = 8;

const lineBreaks = (value: string) => value.match(LINE_BREAK)?.length ?? 0;

/** What a browser's own field makes of the line breaks in a text. */
const asShown = (value: string) => value.replace(LINE_BREAK, '\n');

/**
 * The value that `typed` stands for. A field shows every line break as `\n`, so an edit of a value
 * saved with others, such as `\r\n`, takes what was not typed from the value itself.
 */
export function withOwnLineBreaks(value: string, typed: string): string {
  if (!value.includes('\r')) return typed;
  const own = value.match(/\r\n|[^]/g) ?? [];
  const same = (at: number, typedAt: number) => asShown(own[at]) === typed[typedAt];
  const shortest = Math.min(own.length, typed.length);
  let start = 0;
  while (start < shortest && same(start, start)) start += 1;
  let end = 0;
  while (end < shortest - start && same(own.length - 1 - end, typed.length - 1 - end)) end += 1;
  return [
    ...own.slice(0, start),
    typed.slice(start, typed.length - end),
    ...own.slice(own.length - end),
  ].join('');
}

interface ValueProps {
  label: string;
  value: string;
  placeholder: string;
  onChange: (value: string) => void;
}

/** A value that may be read: the field shows all of its lines. */
export function PlainValue({ label, value, placeholder, onChange }: ValueProps) {
  const shown = asShown(value);
  return (
    <textarea
      aria-label={label}
      className="ui-input col-span-2 w-full min-w-0 !resize-none !py-1 font-mono [scrollbar-width:none] sm:col-span-1 [@media(pointer:coarse)]:!py-[11px]"
      rows={Math.min(lineBreaks(shown) + 1, MAX_LINES)}
      wrap="off"
      autoComplete="off"
      spellCheck={false}
      value={shown}
      placeholder={placeholder}
      onChange={(e) => onChange(withOwnLineBreaks(value, e.target.value))}
    />
  );
}

/**
 * A Secret, hidden as it is typed. Only a field of one line can hide its text, and it drops the
 * line breaks of what is pasted. So a text with line breaks is taken from the clipboard itself. It
 * can then be cleared but not edited, as an edit of what the field holds would lose them.
 */
export function SecretValue({
  label,
  value,
  placeholder,
  onChange,
  clearLabel,
}: ValueProps & { clearLabel: string }) {
  const t = useT();
  const noteId = useId();
  const input = useRef<HTMLInputElement>(null);
  const breaks = lineBreaks(value);

  function take(event: SyntheticEvent<HTMLInputElement>, data: DataTransfer) {
    const text = data.getData('text/plain');
    const { readOnly, selectionStart, selectionEnd } = event.currentTarget;
    if (readOnly || !lineBreaks(text)) return;
    event.preventDefault();
    const before = value.slice(0, selectionStart ?? value.length);
    // The clipboard of Windows writes each as `\r\n`, which no field keeps.
    onChange(`${before}${asShown(text)}${value.slice(selectionEnd ?? value.length)}`);
  }

  let note: ReactNode = null;
  if (breaks) {
    note = (
      <div className="flex flex-wrap items-baseline gap-x-2 px-1 text-xs text-secondary">
        <p id={noteId} role="status">
          {t('environment.secretLineBreaks', { count: breaks })}
        </p>
        <Button
          look="text"
          className="text-xs"
          aria-label={clearLabel}
          onClick={() => {
            onChange('');
            input.current?.focus();
          }}
        >
          {t('environment.clearValue')}
        </Button>
      </div>
    );
  }
  return (
    <div className="col-span-2 min-w-0 space-y-1 sm:col-span-1">
      <input
        ref={input}
        aria-label={label}
        aria-describedby={breaks ? noteId : undefined}
        className="ui-input w-full min-w-0 font-mono"
        type="password"
        autoComplete="off"
        spellCheck={false}
        readOnly={breaks > 0}
        value={value}
        placeholder={placeholder}
        // Leaving the field can say again what it shows, which has no line breaks.
        onChange={(e) => {
          if (!breaks) onChange(e.target.value);
        }}
        onPaste={(e: ClipboardEvent<HTMLInputElement>) => take(e, e.clipboardData)}
        onDrop={(e: DragEvent<HTMLInputElement>) => take(e, e.dataTransfer)}
      />
      {note}
    </div>
  );
}
