'use client';

import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import toast from 'react-hot-toast';

import { showActionToast } from '@/components/ui/ActionToast';
import { useAction } from '@/lib/useAction';

import { questionAt, type Question } from './conflicts';
import { focusAfterToast } from './focusSetting';
import { sayWithWarning } from './saveWarning';
import type {
  Change,
  Conflict,
  Refusal,
  Save,
  SavedAt,
  SavedDocument,
  SaveOutcome,
  SettingField,
  SettingValue,
  ValueRef,
} from './types';
import { useValueWords } from './valueWords';
import {
  ANSWER_LOST,
  idOf,
  inOneDocument,
  isChange,
  isShared,
  refOf,
  refusalOf,
  saidInRow,
  sameValue,
  valueInWords,
  valueWithout,
} from './words';

/** What an administrator has entered and not saved. */
interface Draft {
  /** The setting as it was then, for when it is gone. */
  field: SettingField;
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
  conflict: Question | null;
  /** Of a secret that is saved, the settings that say where it is sent, as they will be. */
  destinations: { field: SettingField; value: SettingValue }[];
}

/** An unsaved change that no save holds: its setting is gone, or cannot be changed any more. */
export interface LeftOut {
  id: string;
  field: SettingField;
  why: string;
}

/** Reads a setting as the page shows it: what is entered, else what is saved. */
export type ValueReader = (setting: ValueRef) => SettingValue | undefined;

export interface ValueEditorOptions {
  /** Every setting of the editor, in the order of the page: the same array until they change. */
  fields: readonly SettingField[];
  savedOf: (field: SettingField) => SavedAt;
  save: Save;
  /** Whether a setting applies while others have the values `valueOf` reads. */
  applies?: (field: SettingField, valueOf: ValueReader) => boolean;
  /** The setting that keeps one from applying. */
  governor?: (field: SettingField, valueOf: ValueReader) => SettingField | null;
  /** Why a setting that was changed is not in `fields` any more, as a sentence. */
  whyGone?: (field: SettingField) => string | undefined;
  /** Refusals by a rule between settings, by the `idOf` the setting to correct. */
  check?: (changes: Change[]) => Record<string, string>;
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

/** The change that a refusal of `named`, which is not in the review, is about. */
function otherHalf(named: Refusal, unsaved: Unsaved[], fields: readonly SettingField[]) {
  const about = fields.find((field) => idOf(field) === idOf(named));
  const near = unsaved.filter(({ change }) => inOneDocument(change, named));
  return (
    // A saved secret is refused because of where it would be sent now.
    near.find(({ change }) => about?.sentTo?.includes(change.key)) ??
    near.find(({ field }) => field.path.join('/') === about?.path.join('/')) ??
    near[0] ??
    unsaved[0]
  );
}

type SaveMade = Extract<SaveOutcome, { saved: unknown }>;

/** A save whose answer was lost, and the way to see whether it was made (`SaveOutcome`). */
interface LostSave {
  sent: Unsaved[];
  look: () => Promise<SavedDocument[] | null>;
  until: number;
}
/** A save that has not appeared by then is not coming. */
const LOST_MS = 120_000;

/**
 * The new values are read before a save has ended: until then the review shows what was `sent`, and
 * the bar has none of it.
 */
const shownWhile = (sent: Unsaved[] | null | false, waiting: Unsaved[], leftOut: LeftOut[]) =>
  sent
    ? { unsaved: sent, leftOut: leftOut.filter(({ id }) => !sent.some((one) => one.id === id)) }
    : { unsaved: waiting, leftOut };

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
  const { fields, savedOf, save, applies, governor, whyGone, check } = options;
  const words = useValueWords();
  const [drafts, setDrafts] = useState<Drafts>({});
  /** What the last save said about single values, until each is answered. */
  const [refused, setRefused] = useState<Record<string, Refusal>>({});
  const [conflicts, setConflicts] = useState<Record<string, Conflict>>({});
  const [reviewing, setReviewing] = useState(false);
  const [lost, setLost] = useState<LostSave | null>(null);
  const sending = useAction();
  const sentNow = useRef<Unsaved[] | null>(null);
  const latest = useRef({ options, unsaved: [] as Unsaved[], onlyLeftOut: false });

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

  const known = useMemo(() => new Map(fields.map((field) => [idOf(field), field])), [fields]);
  const valueOf = useMemo(
    (): ValueReader => (setting) => {
      const field = known.get(idOf(setting));
      if (!field) return undefined;
      const saved = savedOf(field);
      const draft = drafts[idOf(field)];
      if (!draft || field.kind === 'secret') return saved.value;
      return draft.to ?? valueWithout(field, saved);
    },
    [known, savedOf, drafts],
  );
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
    const savedAt = (place: ValueRef) => {
      const one = known.get(idOf(place));
      return one && savedOf(one);
    };
    const destinations = (draft.to === null ? [] : (field.sentTo ?? [])).flatMap((place) => {
      const one = known.get(idOf({ ...refOf(field), key: place }));
      return one ? [{ field: one, value: valueOf(one) ?? one.default }] : [];
    });
    // Every server has got meanwhile what I entered for this one: there is nothing to ask.
    const from = isShared(saved, draft.to) ? saved.value : draft.from;
    return [
      {
        id,
        field,
        saved,
        change: { ...refOf(field), from: draft.from, to: draft.to, revision: draft.revision },
        after: draft.to ?? valueWithout(field, saved),
        conflict: questionAt(field, from, saved, conflicts[id], savedAt),
        destinations,
      },
    ];
  });
  const gone = Object.entries(drafts)
    .filter(([id, { field, to }]) => !known.has(id) && !isOpened(field, to))
    .map(([id, { field }]) => ({ id, field, why: whyGone?.(field) ?? words.noLongerApplies }));
  const idle = fields.flatMap((field): LeftOut[] => {
    const id = idOf(field);
    const draft = drafts[id];
    if (!draft || !isChange(field, savedOf(field), draft.to)) return [];
    if (entered.some((one) => one.id === id)) return [];
    const by = governor?.(field, valueOf);
    const now = by && words.isNow(by.label, valueInWords(by, valueOf(by) ?? by.default, words));
    return [{ id, field, why: field.readOnly ?? now ?? words.noLongerApplies }];
  });
  const crossed = check?.(entered.map(({ change }) => change)) ?? {};
  const waiting = entered.map((one): Unsaved => {
    const own = refusalOf(one.field, one.change.to, words) ?? crossed[one.id];
    const { message } = refused[one.id] ?? {};
    return { ...one, refusal: own ?? (message ? saidInRow(one.field, message) : null) };
  });
  // The other half of a pair may not be in the review: what it refuses is said at one that is.
  // A stored value that cannot be used is said at its own row (`refusalAt`).
  for (const refusal of Object.values(refused)) {
    if (waiting.some(({ id }) => id === idOf(refusal)) || brokenOf([refusal], options)) continue;
    const at = otherHalf(refusal, waiting, fields);
    if (at) at.refusal ??= refusal.message;
  }
  const notSaved = [...idle, ...gone];
  const { unsaved, leftOut } = shownWhile(sending.busy && sentNow.current, waiting, notSaved);
  const onlyLeftOut = !waiting.length && notSaved.length > 0;
  latest.current = { options, unsaved, onlyLeftOut };

  /** Every setting a rule refuses, one that is not changed itself included. */
  const refusalAt = (field: SettingField): string | undefined => {
    const id = idOf(field);
    const { message } = refused[id] ?? {};
    const broken = message && savedOf(field).problem !== undefined;
    return (
      unsaved.find((one) => one.id === id)?.refusal ??
      crossed[id] ??
      (broken ? saidInRow(field, message) : undefined)
    );
  };
  const blocked =
    shown.find((field) => {
      const draft = drafts[idOf(field)];
      const change = unsaved.find((one) => one.id === idOf(field));
      return crossed[idOf(field)] ?? (change && draft && refusalOf(field, draft.to));
    }) ?? null;
  const blockedWhy = blocked
    ? (crossed[idOf(blocked)] ?? words.notAllowed(blocked.label))
    : undefined;
  /** The secret that has to be entered again because of the change of `field`. */
  const secretFor = (field: SettingField) => {
    if (!unsaved.some(({ id }) => id === idOf(field))) return undefined;
    return shown.find((one) => {
      const goesThere = one.document === field.document && one.sentTo?.includes(field.key);
      return goesThere && crossed[idOf(one)];
    });
  };
  const show = useCallback((field: SettingField) => latest.current.options.onShow?.(field), []);

  const { run, clear } = sending;
  /** An edit may answer a refusal of another value too, so the next save asks again about all. */
  const answered = useCallback(
    (id: string) => {
      // What is found saved later may be somebody else's, or mine from another tab.
      setLost((one) => {
        const sent = one?.sent.filter((change) => change.id !== id);
        if (!one || !sent || sent.length === one.sent.length) return one;
        return sent.length ? { ...one, sent } : null;
      });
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
      // What every server has, entered again, leaves the server with that. `keepHere` does not.
      const isNew = (value: SettingValue | null) =>
        isChange(field, saved, value) && !isShared(saved, value);
      const keep = isNew(to) || isOpened(field, to);
      setDrafts((all) => {
        if (!keep) return without(all, [id]);
        const draft = all[id];
        // One that somebody else has saved meanwhile is no change, and this starts from theirs.
        const goesOn = draft && (field.kind === 'secret' || isNew(draft.to));
        const { from, revision } = goesOn ? draft : { from: saved.value, revision: saved.revision };
        return { ...all, [id]: { field, from, to, revision } };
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
      setDrafts((all) => ({ ...all, [id]: { field, from: value, to: value, revision } }));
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

  /** Saves over what somebody else saved, or sends a secret where it goes now. */
  const keepMine = ({ id, field, saved, conflict }: Unsaved) => {
    if (!conflict) return;
    const { revision } = conflict;
    const from = conflict.value ?? valueWithout(field, saved);
    setDrafts((all) => ({ ...all, [id]: { ...all[id], from, revision } }));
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
    setLost(null);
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
    const refusedOne = latest.current.unsaved.find(({ refusal }) => refusal !== null);
    if (refusedOne) latest.current.options.onShow?.(refusedOne.field);
  }, []);

  /** After a save that was made. A change that was edited since it was sent stays. */
  const finish = useCallback(
    (sent: Unsaved[], { saved, warning }: SaveMade) => {
      setDrafts((all) =>
        Object.fromEntries(
          Object.entries(all).filter(
            ([id, { to }]) => !sent.some((one) => one.id === id && Object.is(one.change.to, to)),
          ),
        ),
      );
      if (warning !== undefined) {
        sayWithWarning(warning);
        return;
      }
      const { save: send } = latest.current.options;
      // It is there: the review, which every save starts from, came with it.
      void import('./savedMessage').then((said) => said.sayItIsSaved(sent, saved, send, words));
    },
    [words],
  );

  // Each time the page has read the settings: the server may have been slow, or out of reach.
  useEffect(() => {
    if (!lost) return undefined;
    let over = false;
    const { sent, look, until } = lost;
    const late = Date.now() > until;
    const settle = (saved: SavedDocument[] | null) => {
      const left = sent.some(({ field, change }) => isChange(field, savedOf(field), change.to));
      if (over || (!saved && left && !late)) return;
      setLost(null);
      if (!saved && left) return;
      clear();
      if (saved) finish(sent, { saved });
      // The values are there, whoever saved them, and leave the review.
      else sayWithWarning(ANSWER_LOST);
    };
    (late ? Promise.resolve(null) : look()).then(settle, () => settle(null));
    return () => {
      over = true;
    };
  }, [lost, savedOf, clear, finish]);

  const saveAll = (note: string) =>
    run(async () => {
      const sent = unsaved;
      sentNow.current = sent;
      setLost(null);
      setRefused({});
      setConflicts({});
      const outcome = await save(
        sent.map(({ change }) => change),
        note,
      );
      if ('failed' in outcome) {
        if (outcome.look) setLost({ sent, look: outcome.look, until: Date.now() + LOST_MS });
        // The review closes with the last change that can be saved.
        if (latest.current.onlyLeftOut) sayWithWarning(outcome.failed);
        throw new Error(outcome.failed);
      }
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
        finish(sent, outcome);
        setReviewing(false);
      }
    });

  return {
    /** The settings that apply now, in the order of the page. */
    fields: shown,
    valueOf,
    unsaved,
    leftOut,
    /** The first setting whose value keeps the review closed. */
    blocked,
    /** What is wanted before the review opens. */
    blockedWhy,
    secretFor,
    show,
    draftOf: (field: SettingField) => drafts[idOf(field)]?.to,
    refusalAt,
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
    /**
     * Why nothing could be saved, where it was no single value's doing. After a lost answer a
     * question about one of the values says more.
     */
    failure: lost && unsaved.some(({ conflict }) => conflict) ? null : sending.error,
  };
}

export type ValueEditor = ReturnType<typeof useValueEditor>;
