import toast from 'react-hot-toast';

import { showActionToast } from '@/components/ui/ActionToast';
import { getErrorMessage } from '@/lib/utils/errors';

import { focusAfterToast } from './focusSetting';
import { inPlaceOfLast, sayWithWarning } from './saveWarning';
import type { Change, Replaced, Save, SavedDocument, SettingValue } from './types';
import type { Unsaved } from './useValueEditor';
import type { ValueWords } from './valueWords';
import { followsAll, idOf, inOneDocument, sameValue } from './words';

/** What the server recorded, or the editor's own `from` where that is the text it had to cut. */
function recordedIn({ previous, final, cut }: Replaced, from: SettingValue) {
  if (!cut) return final ? undefined : previous;
  const same =
    typeof from === 'string' && from.startsWith(cut.start) && [...from].length === cut.length;
  return same ? from : undefined;
}

/** The value from before a save, null for the default, or undefined where it is not to be had. */
function valueBefore({ field, saved, change }: Unsaved, was: Replaced | undefined) {
  const { from } = change;
  if (field.kind === 'secret') return (was ? was.previous : from) ? undefined : null;
  if (saved.problem !== undefined) return undefined;
  if (saved.followsDefault) return null;
  const value = was ? recordedIn(was, from) : followsAll(saved) ? null : from;
  // A value of its own stays its own, also where it is what others have.
  const isDefault =
    saved.everyServer === undefined &&
    field.defaultOf === undefined &&
    value !== undefined &&
    sameValue(value ?? field.default, field.default);
  return isDefault ? null : value;
}

function failureOf(
  outcome: Awaited<ReturnType<Save>>,
  fields: Unsaved[],
  { list, changedAgain }: ValueWords,
): string {
  if ('failed' in outcome) return outcome.failed;
  if ('refused' in outcome) return outcome.refused.map(({ message }) => message).join(' ');
  if ('conflicts' in outcome) {
    const names = outcome.conflicts.map(
      (conflict) => fields.find(({ id }) => id === idOf(conflict))?.field.label ?? conflict.key,
    );
    return changedAgain(list(names));
  }
  return '';
}

/** What a save changed of a document besides what was sent, such as the defaults that it stored. */
function changedBeside(sent: Unsaved[], document: SavedDocument): Change[] | null {
  const { revision, replaced = [], ...place } = document;
  const keys = sent
    .filter(({ change }) => inOneDocument(change, place))
    .map(({ change }) => change.key);
  const beside = replaced.filter(({ key }) => !keys.includes(key));
  if (beside.some(({ final, cut }) => final !== undefined || cut !== undefined)) return null;
  return beside.map(({ key, previous }) => ({
    ...place,
    key,
    from: previous ?? '',
    to: previous,
    revision,
  }));
}

/** Says that `sent` was saved, with the way back to what the server says it replaced. */
export function sayItIsSaved(
  sent: Unsaved[],
  documents: SavedDocument[],
  save: Save,
  words: ValueWords,
) {
  const back: Change[] = [];
  const lost: Unsaved[] = [];
  const others: Unsaved[] = [];
  for (const one of sent) {
    const { change, after } = one;
    const document = documents.find((saved) => inOneDocument(saved, change));
    const was = document?.replaced?.find(({ key }) => key === change.key);
    const to = valueBefore(one, was);
    if (!document || (document.replaced && !was)) others.push(one);
    else if (to === undefined) lost.push(one);
    else {
      const from = one.field.kind === 'secret' ? true : after;
      // The defaults have the revision of then, which the save itself may have raised.
      back.push({ ...change, defaults: undefined, revision: document.revision, from, to });
    }
  }
  const beside = documents.map((document) => changedBeside(sent, document));
  if (back.length) back.push(...beside.flatMap((some) => some ?? []));
  const saved = words.saved(sent.length);
  const names = (some: Unsaved[]) => words.list(some.map(({ field }) => field.label));
  const texts = lost.filter(({ field }) => field.kind !== 'secret');
  // Not without a secret that is lost: a server that was changed with its password goes back only
  // with the password.
  if (!back.length || texts.length < lost.length || beside.includes(null)) {
    const said = texts.length ? words.cannotGoBack(saved, names(texts)) : saved;
    toast.success(said, { id: inPlaceOfLast() });
    return;
  }
  const kept = sent.filter((one) => others.includes(one) || lost.includes(one));
  const message = kept.length ? words.undoLeavesOut(saved, names(kept)) : saved;
  const refused = (why: string) => toast.error(words.notChangedBack(why), { id: inPlaceOfLast() });
  const undo = async () => {
    const focusBack = focusAfterToast(sent[0].id);
    try {
      const outcome = await save(back, '');
      if ('saved' in outcome) {
        if (outcome.warning === undefined)
          toast.success(words.changedBack, { id: inPlaceOfLast() });
        else sayWithWarning(outcome.warning);
      } else if ('failed' in outcome && outcome.lost)
        toast.error(words.undoLost(outcome.failed), { id: inPlaceOfLast() });
      else refused(failureOf(outcome, sent, words));
    } catch (cause) {
      refused(getErrorMessage(cause));
    }
    focusBack();
  };
  const id = inPlaceOfLast();
  showActionToast({ id, message, action: { label: words.undo, run: () => void undo() } });
}
