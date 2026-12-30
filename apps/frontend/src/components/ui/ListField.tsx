'use client';

import { useRef, useState, type ClipboardEvent, type KeyboardEvent } from 'react';

import { announce } from '@/lib/announce';
import { isComposingText } from '@/lib/keyboardShortcuts';
import { useEntries, type EntriesProps } from './listEntries';

/** What sets entries apart in a text, so none holds a space. */
const APART = /[\s,;]+/;

/**
 * Entries that are added and removed one at a time, so that nobody types what sets them apart.
 *
 * Enter, a comma and leaving the field add what is typed; pasted text adds each of its parts.
 */
export function ListField({
  entries,
  onChange,
  label,
  ordered,
  placeholder = 'Add',
  ...input
}: EntriesProps & {
  /** In the empty input, such as "Not set" where there are no entries. */
  placeholder?: string;
  id?: string;
  'aria-describedby'?: string;
  'aria-invalid'?: boolean;
}) {
  const [typed, setTyped] = useState('');
  const field = useRef<HTMLInputElement>(null);
  const { box, onAdderKey } = useEntries({ entries, onChange, label, ordered, after: field });

  const add = (text: string) => {
    const fresh = [...new Set(text.split(APART))].filter((part) => part && !entries.includes(part));
    setTyped('');
    if (!fresh.length) return;
    onChange([...entries, ...fresh]);
    announce(`${fresh.join(', ')} added`);
  };

  const typing = (event: KeyboardEvent<HTMLInputElement>) => {
    if (isComposingText(event.nativeEvent)) return;
    if (event.key === 'Enter' || event.key === ',') {
      event.preventDefault();
      add(typed);
      return;
    }
    const { selectionStart, selectionEnd } = event.currentTarget;
    const atStart = selectionStart === 0 && selectionEnd === 0;
    if (event.key === 'Backspace' ? !typed : atStart) onAdderKey(event);
  };

  const pasting = (event: ClipboardEvent<HTMLInputElement>) => {
    const text = event.clipboardData.getData('text').trim();
    if (!APART.test(text)) return;
    event.preventDefault();
    add(`${typed} ${text}`);
  };

  return box(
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
      className="h-6 min-w-[90px] flex-1 bg-transparent px-1.5 text-base outline-none md:text-sm placeholder:text-muted [@media(pointer:coarse)]:-my-1 [@media(pointer:coarse)]:h-11"
    />,
  );
}
