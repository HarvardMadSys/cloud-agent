import { useState } from 'react';

import { ShowMore } from '@/components/ui/ShowMore';

import { useReviewWords } from './reviewWords';
import type { ChangedBeside, SettingField, SettingValue } from './types';
import type { ValueEditor } from './useValueEditor';
import { useValueWords, type ValueWords } from './valueWords';
import { idOf, sameValue, valueInLine } from './words';

/** How many are shown of a longer list. The service names the one that matters most first. */
const FIRST = 3;

/** What it is now and, where that is told, what it was. Null is a text that is not told. */
export function changeOf(
  { value, previous }: Pick<ChangedBeside, 'value' | 'previous'>,
  field: SettingField | undefined,
  words: ValueWords,
): { now: string | null; before?: string } {
  // Of a text that can hold a credential the service says only whether there is one.
  if (typeof value === 'boolean' && field?.kind !== 'boolean') return { now: null };
  const inWords = (one: SettingValue) => (field ? valueInLine(field, one, words) : String(one));
  const told = previous !== undefined && !sameValue(previous, value);
  return { now: inWords(value), before: told ? inWords(previous) : undefined };
}

/** Each person with what they changed, in the order they are first named. */
function byPerson(changes: ChangedBeside[]): ChangedBeside[][] {
  const people = new Map<string, ChangedBeside[]>();
  for (const change of changes) {
    const name = change.by ?? '';
    people.set(name, [...(people.get(name) ?? []), change]);
  }
  return [...people.values()];
}

/** Of several changes by one person, the time of the last. */
const lastOf = (changes: ChangedBeside[]) =>
  changes.flatMap(({ at }) => at ?? []).reduce((last, at) => (at > last ? at : last), '');

/** What somebody else changed that the value was reviewed with, by its place in the settings. */
export function ChangedBesides({ of, editor }: { of: ChangedBeside[]; editor: ValueEditor }) {
  const words = useValueWords();
  const { showLess, settings: says } = useReviewWords();
  const [open, setOpen] = useState(false);
  const inWords = (change: ChangedBeside) => {
    const field = editor.fieldOf(change);
    const name = field ? [...field.path, field.label].join(' › ') : change.key;
    return { name, ...changeOf(change, field, words) };
  };
  if (of.length === 1) {
    const { name, now, before } = inWords(of[0]);
    return <p>{says.destination(name, now, of[0].by, of[0].at, before)}</p>;
  }
  // One alone is not worth a press.
  const isLong = of.length > FIRST + 1;
  return (
    <>
      {byPerson(isLong && !open ? of.slice(0, FIRST) : of).map((changes, index) => (
        <div key={changes[0].by ?? ''} className={index ? 'mt-1.5' : ''}>
          <p>{says.changedThese(changes[0].by, lastOf(changes) || undefined)}</p>
          <ul className="list-disc pl-4 marker:text-muted">
            {changes.map((change) => {
              const { name, now, before } = inWords(change);
              return <li key={idOf(change)}>{says.oneOfThese(name, now, before)}</li>;
            })}
          </ul>
        </div>
      ))}
      {isLong ? (
        <ShowMore open={open} onClick={() => setOpen(!open)}>
          {open ? showLess : says.moreOfThese(of.length - FIRST)}
        </ShowMore>
      ) : null}
    </>
  );
}
