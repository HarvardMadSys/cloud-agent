'use client';

import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import toast from 'react-hot-toast';

import { showActionToast } from '@/components/ui/ActionToast';
import { useAction } from '@/lib/useAction';

import { changeAbout, keptWith, neededWith, resolvedWith, type Resolve } from './besides';
import { questionAt, type Question } from './conflicts';
import { focusAfterToast } from './focusSetting';
import { sayItIsSaved, sayWithWarning } from './savedMessage';
import type {
  Change,
  Conflict,
  Needed,
  Refusal,
  Save,
  SavedAt,
  SettingField,
  SettingValue,
  ValueReader,
  ValueRef,
} from './types';
import { useValueWords } from './valueWords';
import {
  idOf,
  inOneDocument,
  isChange,
  isShared,
  refOf,
  refusalOf,
  sameValue,
  valueInWords,
  valueNow,
  valueWithout,
} from './words';

export type { ValueReader };

/** What an administrator has entered and not saved. */
interface Draft {
  /** What was saved when they entered it. */
  from: SettingValue;
  /** Null for the default. A number that is none yet is NaN. */
  to: SettingValue | null;
  /**
   * The revision that `from` was read with. What is read later never raises it: that would hide
   * from the server what somebody else has saved since, which this page cannot tell of a secret.
   * Only an answer to a question about the setting does.
   */
  revision: number;
  /** The same of the document with its defaults, where another one has them. */
  defaults?: number;
}
type Drafts = Record<string, Draft>;

/** One unsaved change, in the order of the page. */
export interface Unsaved {
  id: string;
  field: SettingField;
  saved: SavedAt;
  change: Change;
  /** The value it leaves the setting at. */
  after: SettingValue;
  refusal: string | null;
  /** What it needs that is not in the review itself, as the page knows or the last save said. */
  needs: Needed[];
  /** The settings without a value whose defaults it stores with it, so that they stay. */
  keeps: { field: SettingField; value: SettingValue }[];
  conflict: Question | null;
  /** Of a secret that is saved, the settings that say where it is sent, as they will be. */
  destinations: { field: SettingField; value: SettingValue }[];
}

/** An unsaved change that no save holds, since its setting cannot be changed any more. */
export interface LeftOut {
  id: string;
  field: SettingField;
  why: string;
}

export interface ValueEditorOptions {
  /** Every setting of the editor, in the order of the page: the same array until they change. */
  fields: readonly SettingField[];
  savedOf: (field: SettingField) => SavedAt;
  save: Save;
  /** Whether a setting applies while others have the values `valueOf` reads. */
  applies?: (field: SettingField, valueOf: ValueReader) => boolean;
  /** A field as it is while others have the values `valueOf` reads, such as its default. */
  resolve?: Resolve;
  /** The change with which every setting of its document that has no value keeps its default. */
  keeper?: (changes: Change[], valueOf: ValueReader) => Change | undefined;
  /**
   * What is entered with a value, such as no account with another provider. Undefined, given or
   * answered, is the saved value.
   */
  along?: (
    field: SettingField,
    to: SettingValue | null | undefined,
  ) => [field: SettingField, to: SettingValue | null | undefined][];
  /** The setting that keeps one from applying. */
  governor?: (field: SettingField, valueOf: ValueReader) => SettingField | null;
  /** Refusals by a rule between settings, by the `idOf` the setting to correct. */
  check?: (changes: Change[], valueOf: ValueReader) => Record<string, string>;
  /** Reads again what is saved for a setting, for the page too. */
  readAgain?: (field: SettingField) => Promise<SavedAt>;
  /** Takes the administrator to a setting, wherever the editor shows it. */
  onShow?: (field: SettingField) => void;
}

const without = <Value>(record: Record<string, Value>, ids: string[]) =>
  ids.some((id) => id in record)
    ? Object.fromEntries(Object.entries(record).filter(([id]) => !ids.includes(id)))
    : record;

const byId = <Item extends Refusal | Conflict>(items: Item[]) =>
  Object.fromEntries(items.map((item) => [idOf(item), item]));

/** The first setting of `refusals` whose stored value cannot be used. */
const brokenOf = (refusals: Refusal[], { fields, savedOf }: ValueEditorOptions) =>
  fields.find(
    (field) =>
      refusals.some((refusal) => idOf(refusal) === idOf(field)) &&
      savedOf(field).problem !== undefined,
  );

/** Whether something has to be entered before it can be saved, here or for another setting. */
export const isRefused = ({ refusal, needs }: Unsaved) =>
  refusal !== null || needs.some(({ unsure }) => !unsure);

/** Whether this is the field of a secret that is open and still empty. */
const isOpened = (field: SettingField, draft: SettingValue | null) =>
  field.kind === 'secret' && draft === '';

/** The message that offers discarded changes back. */
const DISCARDED = 'settings-discarded';

/**
 * The unsaved values of one editor, their review and their save. It holds for as long as the
 * editor is on screen, whichever part of it is shown.
 */
export function useValueEditor(options: ValueEditorOptions) {
  const { fields, savedOf, save, applies, resolve, keeper, governor, check } = options;
  const words = useValueWords();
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

  // A draft that is saved has done its work, whoever saved it. Kept, it would come back as a change
  // once somebody saves another value, with a revision at which the server sees no conflict.
  useEffect(() => {
    const done = fields.filter((field) => {
      const draft = drafts[idOf(field)];
      if (!draft || isOpened(field, draft.to)) return false;
      return !isChange(field, savedOf(field), draft.to);
    });
    if (done.length) setDrafts((all) => without(all, done.map(idOf)));
  }, [fields, savedOf, drafts]);

  const { fieldOf, valueOf } = useMemo(
    () => resolvedWith(fields, savedOf, drafts, resolve),
    [fields, savedOf, drafts, resolve],
  );
  const shown = useMemo(() => {
    const some = applies ? fields.filter((field) => applies(field, valueOf)) : fields;
    return resolve ? some.map((field) => fieldOf(field) ?? field) : some;
  }, [fields, applies, resolve, fieldOf, valueOf]);

  const entered = shown.flatMap((field): Omit<Unsaved, 'refusal' | 'needs' | 'keeps'>[] => {
    const id = idOf(field);
    const draft = drafts[id];
    if (!draft || field.readOnly !== undefined) return [];
    const saved = savedOf(field);
    if (!isChange(field, saved, draft.to)) return [];
    const savedAt = (place: ValueRef) => {
      const one = fieldOf(place);
      return one && savedOf(one);
    };
    const destinations = (draft.to === null ? [] : (field.sentTo ?? [])).flatMap((place) => {
      const one = fieldOf({ ...refOf(field), key: place });
      return one ? [{ field: one, value: valueOf(one) ?? one.default }] : [];
    });
    // Every server has got meanwhile what I entered for this one: there is nothing to ask.
    const goesOn = isShared(saved, draft.to) || saved.followsDefault;
    const from = goesOn ? valueNow(field, saved) : draft.from;
    return [
      {
        id,
        field,
        saved,
        change: { ...refOf(field), ...draft, from },
        after: draft.to ?? valueWithout(field, saved),
        conflict: questionAt(field, from, saved, conflicts[id], savedAt),
        destinations,
      },
    ];
  });
  const leftOut = fields.flatMap((plain): LeftOut[] => {
    const field = fieldOf(plain) ?? plain;
    const id = idOf(field);
    const draft = drafts[id];
    if (!draft || !isChange(field, savedOf(field), draft.to)) return [];
    if (entered.some((one) => one.id === id)) return [];
    const by = governor?.(field, valueOf);
    const now = by && words.isNow(by.label, valueInWords(by, valueOf(by) ?? by.default, words));
    return [{ id, field, why: field.readOnly ?? now ?? words.noLongerApplies }];
  });
  const changes = entered.map(({ change }) => change);
  const crossed = check?.(changes, valueOf) ?? {};
  const keeps = keeper?.(changes, valueOf);
  const kept = keeps ? keptWith(keeps, shown, changes, savedOf) : [];
  const waiting = entered.map((one): Unsaved => {
    const own = refusalOf(one.field, one.change.to, words) ?? crossed[one.id];
    return {
      ...one,
      refusal: own ?? refused[one.id]?.message ?? null,
      needs: (one.change.to === true && one.field.needs) || [],
      keeps: keeps && idOf(keeps) === one.id ? kept : [],
    };
  });
  // The other half of a pair may not be in the review: what it refuses is said at one that is.
  // A stored value that cannot be used is said at its own row (`refusalAt`).
  for (const refusal of Object.values(refused)) {
    const id = idOf(refusal);
    if (waiting.some((one) => one.id === id) || brokenOf([refusal], options)) continue;
    const field = fieldOf(refusal);
    // What another choice has made needless is not missing any more.
    if (field && applies && !applies(field, valueOf)) continue;
    const at = changeAbout(refusal, waiting, field, keeps);
    if (at) at.needs = neededWith(at.needs, { id, field, message: refusal.message });
  }
  // The new values are read before the save has ended: until then the review shows what was sent.
  const unsaved = sending.busy && sentNow.current ? sentNow.current : waiting;
  latest.current = { options, unsaved };

  /** Every setting a rule refuses, one that is not changed itself included. */
  const refusalAt = (field: SettingField): string | undefined => {
    const id = idOf(field);
    const broken = savedOf(field).problem === undefined ? undefined : refused[id]?.message;
    return unsaved.find((one) => one.id === id)?.refusal ?? crossed[id] ?? broken;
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
      const { unsaved: others } = latest.current;
      // What another change still needs is listed with it until it is entered.
      const needed = others.flatMap((one) => (one.id === id ? [] : one.needs));
      const still = new Set(needed.map((one) => one.id).filter((one) => one !== id));
      setRefused((all) =>
        Object.fromEntries(Object.entries(all).filter(([one]) => still.has(one))),
      );
      setConflicts((all) => without(all, [id]));
      clear();
    },
    [clear],
  );

  const enter = useCallback(
    (field: SettingField, to: SettingValue | null) => {
      const id = idOf(field);
      const saved = latest.current.options.savedOf(field);
      // What every server has, entered again, leaves the server with that. `keepHere` does not.
      const isNew = (value: SettingValue | null) =>
        isChange(field, saved, value) && !isShared(saved, value);
      const keep = isNew(to) || isOpened(field, to);
      setDrafts((all) => {
        if (!keep) return without(all, [id]);
        const draft = all[id];
        // One that somebody else has saved meanwhile is no change, and this starts from theirs.
        const goesOn = draft && (field.kind === 'secret' || isNew(draft.to));
        const { revision, defaults } = saved;
        const start = goesOn ? draft : { from: valueNow(field, saved), revision, defaults };
        return { ...all, [id]: { ...start, to } };
      });
      answered(id);
    },
    [answered],
  );

  /**
   * Makes what every server has the value of this server, so that a later change for every server
   * leaves it as it is.
   */
  const keepHere = useCallback(
    (field: SettingField) => {
      const id = idOf(field);
      const { value, revision } = latest.current.options.savedOf(field);
      setDrafts((all) => ({ ...all, [id]: { from: value, to: value, revision } }));
      answered(id);
    },
    [answered],
  );

  const takeBack = useCallback(
    (field: SettingField) => {
      const id = idOf(field);
      setDrafts((all) => without(all, [id]));
      answered(id);
    },
    [answered],
  );
  const put = useCallback(
    (field: SettingField, to: SettingValue | null | undefined) => {
      for (const [one, value] of [
        [field, to] as const,
        ...(latest.current.options.along?.(field, to) ?? []),
      ]) {
        if (value === undefined) takeBack(one);
        else enter(one, value);
      }
    },
    [enter, takeBack],
  );
  const edit = useCallback((field: SettingField, to: SettingValue | null) => put(field, to), [put]);
  const undo = useCallback((field: SettingField) => put(field, undefined), [put]);

  /** Saves over what somebody else saved, or sends a secret where it goes now. */
  const keepMine = ({ id, field, saved, conflict }: Unsaved) => {
    if (!conflict) return;
    const { revision, defaults, beside } = conflict;
    const from = conflict.value ?? valueWithout(field, saved);
    const others = unsaved.filter((one) => one.id !== id && inOneDocument(one.change, field));
    // What is listed `beside` was reviewed with every change of the document, so the answer is for
    // all of them. One that has a question of its own waits for its own answer.
    const goesFor = (one: Unsaved) => Boolean(beside?.length) && !one.conflict;
    setDrafts((all) => {
      const next = { ...all, [id]: { ...all[id], from, revision } };
      for (const one of others) {
        const at = Math.max(all[one.id].revision, revision);
        if (goesFor(one)) next[one.id] = { ...all[one.id], revision: at };
      }
      if (defaults === undefined) return next;
      // One save names one revision of the defaults, for every change of the document.
      const named = [id, ...others.map((one) => one.id)].map((one) => [
        one,
        { ...next[one], defaults },
      ]);
      return { ...next, ...Object.fromEntries(named) };
    });
    answered(id);
  };

  /**
   * Whether somebody else's value is still the one that the question shows. Otherwise the question
   * shows the one that is saved now.
   */
  const isStillTheirs = async ({ id, field, change, conflict }: Unsaved) => {
    const { readAgain } = latest.current.options;
    if (field.kind === 'secret' || !conflict || !readAgain) return true;
    const now = await readAgain(field).catch(() => null);
    const shownValue = conflict.value ?? valueWithout(field, now ?? { value: field.default });
    if (!now || sameValue(now.value, shownValue)) return true;
    const { value, revision } = now;
    setConflicts((all) => ({ ...all, [id]: { ...refOf(change), value, revision } }));
    return false;
  };

  /** Drops every change, or `only` those that no save holds, and offers them back. */
  const discard = (only?: LeftOut[]) => {
    const some = only ?? [...unsaved, ...leftOut];
    // A secret that was opened and not entered is no change, and is closed with the rest.
    const ids = only ? only.map(({ id }) => id) : Object.keys(drafts);
    const held = Object.fromEntries(Object.entries(drafts).filter(([id]) => ids.includes(id)));
    const count = some.length;
    const first = some[0].id;
    setDrafts((all) => without(all, ids));
    setRefused({});
    setConflicts((all) => without(all, ids));
    clear();
    showActionToast({
      id: DISCARDED,
      message: words.discarded(count),
      action: {
        label: words.undo,
        run: () => {
          const focusBack = focusAfterToast(first);
          setDrafts((all) => ({ ...held, ...all }));
          focusBack();
        },
      },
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
    const refusedOne = latest.current.unsaved.find(isRefused);
    if (refusedOne) latest.current.options.onShow?.(refusedOne.field);
  }, []);
  /** Goes to a setting that a change needs, from its row or from the review. */
  const goTo = useCallback((field: SettingField) => {
    setReviewing(false);
    latest.current.options.onShow?.(field);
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
      if ('conflicts' in outcome) setConflicts(byId(outcome.conflicts));
      else if ('refused' in outcome) {
        setRefused(byId(outcome.refused));
        const elsewhere = outcome.refused.filter(
          (refusal) => !sent.some(({ id }) => id === idOf(refusal)),
        );
        const broken = brokenOf(elsewhere, latest.current.options);
        // Nothing in the review can answer it.
        if (broken) {
          setReviewing(false);
          latest.current.options.onShow?.(broken);
        }
      } else {
        // One edited since it was sent stays.
        setDrafts((all) =>
          Object.fromEntries(
            Object.entries(all).filter(
              ([id, { to }]) => !sent.some((one) => one.id === id && Object.is(one.change.to, to)),
            ),
          ),
        );
        setReviewing(false);
        if (outcome.warning === undefined) {
          sayItIsSaved(sent, outcome.saved, latest.current.options.save, words);
        } else sayWithWarning(outcome.warning);
      }
    });

  return {
    /** The settings that apply now, in the order of the page. */
    fields: shown,
    fieldOf,
    valueOf,
    unsaved,
    leftOut,
    /** The first setting whose value keeps the review closed. */
    blocked,
    draftOf: (field: SettingField) => drafts[idOf(field)]?.to,
    refusalAt,
    /** What the unsaved value of the setting needs from elsewhere. */
    needsAt: (field: SettingField) => {
      const needs = unsaved.find((one) => one.id === idOf(field))?.needs;
      return needs?.length ? needs : undefined;
    },
    goTo,
    edit,
    undo,
    keepHere,
    keepMine,
    isStillTheirs,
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
