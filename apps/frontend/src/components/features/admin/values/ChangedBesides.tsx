import { useState } from 'react';

import { ShowMore } from '@/components/ui/ShowMore';

import { useReviewWords, type Became } from './reviewWords';
import type { ChangedBeside, SettingField, SettingValue } from './types';
import type { ValueEditor } from './useValueEditor';
import { useValueWords, type ValueWords } from './valueWords';
import { idOf, sameValue, valueInLine } from './words';

/** How many are shown of a longer list, or more where more of them cost money. */
const FIRST = 3;

/** What it is now and, where that is told, what it was. */
export function becameOf(
  { value, previous }: Pick<ChangedBeside, 'value' | 'previous'>,
  field: SettingField | undefined,
  words: ValueWords,
): Became {
  // Of a text that can hold a credential the service says only whether there is one.
  if (typeof value === 'boolean' && field?.kind !== 'boolean') {
    if (value === previous) return { did: 'changed' };
    return { did: value ? (previous === false ? 'set' : 'changed') : 'removed' };
  }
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

/** What stays shown of a long list: each that costs money, and the first others up to FIRST. */
function shownFirst(changes: ChangedBeside[], costs: (change: ChangedBeside) => boolean) {
  let room = FIRST - changes.filter(costs).length;
  const shown = changes.filter((change) => costs(change) || room-- > 0);
  // One alone is not worth a press.
  return changes.length > shown.length + 1 ? shown : changes;
}

/**
 * What somebody else changed that the value was reviewed with, by its place in the settings. The
 * answer under it is for all of them, so everybody is named with the number of theirs.
 */
export function ChangedBesides({ of, editor }: { of: ChangedBeside[]; editor: ValueEditor }) {
  const words = useValueWords();
  const { showLess, settings: says } = useReviewWords();
  const [open, setOpen] = useState(false);
  const inWords = (change: ChangedBeside) => {
    const field = editor.fieldOf(change);
    const name = field ? [...field.path, field.label].join(' › ') : change.key;
    return [name, becameOf(change, field, words)] as const;
  };
  if (of.length === 1) {
    return <p>{says.destination(...inWords(of[0]), of[0].by, of[0].at)}</p>;
  }
  const first = shownFirst(of, (change) => {
    const field = editor.fieldOf(change);
    // One that this page does not know may cost anything.
    return !field || field.costs === true;
  });
  const shown = new Set(open ? of : first);
  const folded = of.length - first.length;
  return (
    <>
      {byPerson(of).map((changes, index) => {
        const { by } = changes[0];
        const listed = changes.filter((change) => shown.has(change));
        return (
          <div key={by ?? ''} className={index ? 'mt-1.5' : ''}>
            <p>
              {says.changedThese(changes.length, by, lastOf(changes) || undefined)}
              {listed.length ? ':' : '.'}
            </p>
            {listed.length ? (
              <ul className="list-disc pl-4 marker:text-muted">
                {listed.map((change) => (
                  <li key={idOf(change)}>{says.oneOfThese(...inWords(change))}</li>
                ))}
              </ul>
            ) : null}
          </div>
        );
      })}
      {folded ? (
        <ShowMore open={open} onClick={() => setOpen(!open)}>
          {open ? showLess : says.moreOfThese(folded)}
        </ShowMore>
      ) : null}
    </>
  );
}
