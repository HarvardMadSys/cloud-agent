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
  const value = was ? recordedIn(was, from) : followsAll(saved) ? null : from;
  // A server's own value stays its own, also where it is the default.
  const isDefault =
    saved.everyServer === undefined &&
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
      back.push({ ...change, revision: document.revision, from, to });
    }
  }
  const saved = words.saved(sent.length);
  const names = (some: Unsaved[]) => words.list(some.map(({ field }) => field.label));
  const texts = lost.filter(({ field }) => field.kind !== 'secret');
  // Not without a secret that is lost: a server that was changed with its password goes back only
  // with the password.
  if (!back.length || texts.length < lost.length) {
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
