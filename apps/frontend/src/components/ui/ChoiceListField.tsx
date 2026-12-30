'use client';

import { useRef, type KeyboardEvent } from 'react';

import { announce } from '@/lib/announce';
import { useEntries, type EntriesProps } from './listEntries';
import { Select } from './Select';
import type { SelectItem } from './selectModel';

export interface ListChoice {
  value: string;
  label: string;
  /** Listed, with the reason in its label, but not to be added. */
  disabled?: boolean;
}

/** A list field whose entries are chosen from what exists, in place of typed. */
export function ChoiceListField({
  entries,
  onChange,
  label,
  ordered,
  choices,
  most,
  ...select
}: EntriesProps & {
  /** Everything that can be named, also what is in the list. One that is gone shows its value. */
  choices: readonly ListChoice[];
  /** The most entries it takes. */
  most?: number;
  id?: string;
  'aria-describedby'?: string;
  'aria-invalid'?: boolean;
}) {
  const adder = useRef<HTMLButtonElement>(null);
  const { box, onAdderKey } = useEntries({
    entries,
    onChange,
    label,
    ordered,
    after: adder,
    textOf: (entry) => choices.find(({ value }) => value === entry)?.label ?? entry,
  });
  const left = choices.filter(({ value }) => !entries.includes(value));
  // The menu opens all the same, and says why nothing can be added.
  let options: readonly SelectItem[] = left;
  if (!left.length) options = [{ value: 'none', label: 'Nothing left to add', disabled: true }];
  else if (most !== undefined && entries.length >= most) {
    const none = left.map((one) => ({ ...one, disabled: true }));
    options = [{ label: `${most} at most`, options: none }];
  }
  const adding = (event: KeyboardEvent<HTMLDivElement>) => {
    // The menu's keys come here too, through its portal.
    if (event.target === adder.current && !event.defaultPrevented) onAdderKey(event);
  };

  return box(
    <div onKeyDown={adding} className="flex min-w-[90px] flex-1">
      <Select
        {...select}
        ref={adder}
        aria-label={label}
        value=""
        placeholder={entries.length ? 'Add' : 'Not set'}
        options={options}
        onValueChange={(value) => {
          onChange([...entries, value]);
          announce(`${left.find((one) => one.value === value)?.label ?? value} added`);
        }}
        // The frame around the entries shows the focus, as it does for a text field.
        className="h-6 w-full min-w-0 rounded-[6px] px-1.5 text-base focus-visible:!outline-none aria-expanded:!shadow-none md:text-sm [@media(pointer:coarse)]:-my-1 [@media(pointer:coarse)]:h-11"
      />
    </div>,
  );
}
