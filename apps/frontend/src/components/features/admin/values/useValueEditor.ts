'use client';

import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import toast from 'react-hot-toast';

import { showActionToast } from '@/components/ui/ActionToast';
import { useAction } from '@/lib/useAction';
import { getErrorMessage } from '@/lib/utils/errors';

import type {
  Change,
  Conflict,
  Refusal,
  Save,
  Saved,
  SettingField,
  SettingValue,
  ValueRef,
} from './types';
import { countOf, idOf, isChange, refusalOf, sameValue, valueWithout } from './words';

/** What an administrator has entered and not saved. */
interface Draft {
  /** What was saved when they entered it. */
  from: SettingValue;
  /** Null for the default. A number that is none yet is NaN. */
  to: SettingValue | null;
}
type Drafts = Record<string, Draft>;

/** One unsaved change, in the order of the page. */
export interface Unsaved {
  id: string;
  field: SettingField;
  saved: Saved;
  change: Change;
  /** The value it leaves the setting at. */
  after: SettingValue;
  refusal: string | null;
  conflict: Omit<Conflict, 'document' | 'host' | 'key'> | null;
}

/** Reads a setting as the page shows it: what is entered, else what is saved. */
export type ValueReader = (setting: ValueRef) => SettingValue | undefined;

export interface ValueEditorOptions {
  /** Every setting of the editor, in the order of the page: the same array until they change. */
  fields: readonly SettingField[];
  savedOf: (field: SettingField) => Saved;
  save: Save;
  /** Whether a setting applies while others have the values `valueOf` reads. */
  applies?: (field: SettingField, valueOf: ValueReader) => boolean;
  /** Refusals by a rule between settings, by the `idOf` the setting to correct. */
  check?: (changes: Change[]) => Record<string, string>;
  /** Takes the administrator to a setting, wherever the editor shows it. */
  onShow?: (field: SettingField) => void;
}

const without = <Value>(record: Record<string, Value>, ids: string[]) =>
  ids.some((id) => id in record)
    ? Object.fromEntries(Object.entries(record).filter(([id]) => !ids.includes(id)))
    : record;

const byId = <Item extends Refusal | Conflict>(items: Item[]) =>
  Object.fromEntries(items.map((item) => [idOf(item), item]));

/** The change that a refusal of `named`, which is not in the review, is about. */
function otherHalf(named: Refusal, unsaved: Unsaved[], fields: readonly SettingField[]) {
  const group = fields.find((field) => idOf(field) === idOf(named))?.path.join('/');
  const near = unsaved.filter(({ change }) => change.document === named.document);
  return near.find(({ field }) => field.path.join('/') === group) ?? near[0] ?? unsaved[0];
}

/** What takes `change` back, or null where a secret was replaced or removed. */
function takenBack({ field, saved, change, after }: Unsaved): Change | null {
  const { from } = change;
  if (field.kind === 'secret') return from ? null : { ...change, from: true, to: null };
  const own = change.host ? saved.everyServer !== undefined : !sameValue(from, field.default);
  return { ...change, from: after, to: own ? from : null };
}

function failureOf(outcome: Awaited<ReturnType<Save>>, fields: Unsaved[]): string {
  if ('failed' in outcome) return outcome.failed;
  if ('refused' in outcome) return outcome.refused.map(({ message }) => message).join(' ');
  if ('conflicts' in outcome) {
    const names = outcome.conflicts.map(
      (conflict) => fields.find(({ id }) => id === idOf(conflict))?.field.label ?? conflict.key,
    );
    return `${names.join(', ')} changed again since.`;
  }
  return '';
}

/** The message that offers discarded changes back. */
const DISCARDED = 'settings-discarded';

/** Says that `sent` was saved, with the way back. */
function sayItIsSaved(sent: Unsaved[], save: Save) {
  const message = `${countOf(sent.length, 'setting')} saved`;
  const back = sent.flatMap((unsaved) => takenBack(unsaved) ?? []);
  const id = 'settings-saved';
  // Not without a secret that is lost: a server that was changed with its password goes back only
  // with the password.
  if (back.length < sent.length) {
    toast.success(message, { id });
    return;
  }
  const undo = async () => {
    try {
      const outcome = await save(back, '');
      if ('saved' in outcome) {
        toast.success('Changed back', { id });
      } else toast.error(`Not changed back. ${failureOf(outcome, sent)}`, { id });
    } catch (cause) {
      toast.error(`Not changed back. ${getErrorMessage(cause)}`, { id });
    }
  };
  showActionToast({ id, message, action: { label: 'Undo', run: () => void undo() } });
}

/**
 * The unsaved values of one editor, their review and their save. It holds for as long as the
 * editor is on screen, whichever part of it is shown.
 */
export function useValueEditor(options: ValueEditorOptions) {
  const { fields, savedOf, save, applies, check } = options;
  const [drafts, setDrafts] = useState<Drafts>({});
  /** What the last save said about single values, until each is answered. */
  const [refused, setRefused] = useState<Record<string, Refusal>>({});
  const [conflicts, setConflicts] = useState<Record<string, Conflict>>({});
  const [reviewing, setReviewing] = useState(false);
  const sending = useAction();
  const sentNow = useRef<Unsaved[] | null>(null);
  const latest = useRef<{ options: ValueEditorOptions; unsaved: Unsaved[] }>({
    options,
    unsaved: [],
  });

  const valueOf = useMemo((): ValueReader => {
    const known = new Map(fields.map((field) => [idOf(field), field]));
    return (setting) => {
      const field = known.get(idOf(setting));
      if (!field) return undefined;
      const saved = savedOf(field);
      const draft = drafts[idOf(field)];
      if (!draft || field.kind === 'secret') return saved.value;
      return draft.to ?? valueWithout(field, saved);
    };
  }, [fields, savedOf, drafts]);
  const shown = useMemo(
    () => (applies ? fields.filter((field) => applies(field, valueOf)) : fields),
    [fields, applies, valueOf],
  );

  const entered = shown.flatMap((field): Omit<Unsaved, 'refusal'>[] => {
    const id = idOf(field);
    const draft = drafts[id];
    if (!draft || field.readOnly !== undefined) return [];
    const saved = savedOf(field);
    if (!isChange(field, saved, draft.to)) return [];
    const { document, host, key } = field;
    const reported = conflicts[id] ?? null;
    // Known here already where the values were read again since.
    const moved = sameValue(saved.value, draft.from) ? null : { value: saved.value };
    return [
      {
        id,
        field,
        saved,
        change: { document, ...(host ? { host } : {}), key, from: draft.from, to: draft.to },
        after: draft.to ?? valueWithout(field, saved),
        conflict: reported ?? moved,
      },
    ];
  });
  const crossed = check?.(entered.map(({ change }) => change)) ?? {};
  const waiting = entered.map((one): Unsaved => {
    const own = refusalOf(one.field, one.change.to) ?? crossed[one.id] ?? refused[one.id]?.message;
    return { ...one, refusal: own ?? null };
  });
  // The other half of a pair may not be in the review: what it refuses is said at one that is.
  for (const refusal of Object.values(refused)) {
    if (waiting.some(({ id }) => id === idOf(refusal))) continue;
    const at = otherHalf(refusal, waiting, fields);
    if (at) at.refusal ??= refusal.message;
  }
  // The new values are read before the save has ended: until then the review shows what was sent.
  const unsaved = sending.busy && sentNow.current ? sentNow.current : waiting;
  latest.current = { options, unsaved };

  /** Every setting a rule refuses, one that is not changed itself included. */
  const refusalAt = (field: SettingField): string | undefined => {
    const id = idOf(field);
    return unsaved.find((one) => one.id === id)?.refusal ?? crossed[id];
  };
  const blocked =
    shown.find((field) => {
      const draft = drafts[idOf(field)];
      const change = unsaved.find((one) => one.id === idOf(field));
      return crossed[idOf(field)] ?? (change && draft && refusalOf(field, draft.to));
    }) ?? null;

  const { run, clear } = sending;
  /** An edit may answer a refusal of another value too, so the next save asks again about all. */
  const answered = useCallback(
    (id: string) => {
      setRefused({});
      setConflicts((all) => without(all, [id]));
      clear();
    },
    [clear],
  );

  const edit = useCallback(
    (field: SettingField, to: SettingValue | null) => {
      const id = idOf(field);
      const saved = latest.current.options.savedOf(field);
      // The field of a secret stays open while it is empty.
      const keep = isChange(field, saved, to) || (field.kind === 'secret' && to === '');
      setDrafts((all) => {
        if (!keep) return without(all, [id]);
        const draft = all[id];
        // One that somebody else has saved meanwhile is no change, and this starts from theirs.
        const { from } = draft && isChange(field, saved, draft.to) ? draft : { from: saved.value };
        return { ...all, [id]: { from, to } };
      });
      answered(id);
    },
    [answered],
  );

  const undo = useCallback(
    (field: SettingField) => {
      const id = idOf(field);
      setDrafts((all) => without(all, [id]));
      answered(id);
    },
    [answered],
  );

  /** Saves over what somebody else saved meanwhile. */
  const keepMine = ({ id, conflict }: Unsaved) => {
    if (!conflict) return;
    setDrafts((all) => ({ ...all, [id]: { ...all[id], from: conflict.value } }));
    answered(id);
  };

  const discard = () => {
    const held = drafts;
    const count = unsaved.length;
    setDrafts({});
    setRefused({});
    setConflicts({});
    clear();
    showActionToast({
      id: DISCARDED,
      message: `${countOf(count, 'change')} discarded`,
      action: { label: 'Undo', run: () => setDrafts((all) => ({ ...held, ...all })) },
    });
  };

  // Undo would bring them back to an editor that is gone.
  useEffect(() => () => toast.remove(DISCARDED), []);

  /** Opens the review, or goes to the first value that keeps it closed. */
  const review = () => {
    if (!unsaved.length) return;
    if (blocked) {
      options.onShow?.(blocked);
      return;
    }
    // What was refused last may be accepted now, such as an address that could not be reached.
    setRefused({});
    clear();
    setReviewing(true);
  };

  /** Goes back to the rows, to the one that was refused if one was. */
  const closeReview = useCallback(() => {
    setReviewing(false);
    const refusedOne = latest.current.unsaved.find(({ refusal }) => refusal !== null);
    if (refusedOne) latest.current.options.onShow?.(refusedOne.field);
  }, []);

  const saveAll = (note: string) =>
    run(async () => {
      const sent = unsaved;
      sentNow.current = sent;
      setRefused({});
      setConflicts({});
      const outcome = await save(
        sent.map(({ change }) => change),
        note,
      );
      if ('failed' in outcome) throw new Error(outcome.failed);
      if ('refused' in outcome) setRefused(byId(outcome.refused));
      else if ('conflicts' in outcome) setConflicts(byId(outcome.conflicts));
      else {
        // One edited since it was sent stays.
        setDrafts((all) =>
          Object.fromEntries(
            Object.entries(all).filter(
              ([id, { to }]) => !sent.some((one) => one.id === id && Object.is(one.change.to, to)),
            ),
          ),
        );
        setReviewing(false);
        sayItIsSaved(sent, save);
      }
    });

  return {
    /** The settings that apply now, in the order of the page. */
    fields: shown,
    valueOf,
    unsaved,
    /** The first setting whose value keeps the review closed. */
    blocked,
    draftOf: (field: SettingField) => drafts[idOf(field)]?.to,
    refusalAt,
    edit,
    undo,
    keepMine,
    discard,
    review,
    reviewing,
    closeReview,
    save: saveAll,
    saving: sending.busy !== false,
    /** Why nothing could be saved, where it was no single value's doing. */
    failure: sending.error,
  };
}

export type ValueEditor = ReturnType<typeof useValueEditor>;
