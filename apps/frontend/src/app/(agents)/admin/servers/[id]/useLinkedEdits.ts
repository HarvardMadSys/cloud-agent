import { useCallback, useRef } from 'react';

import type { SavedAt, SettingField, SettingValue } from '@/components/features/admin/values/types';
import type { ValueEditor } from '@/components/features/admin/values/useValueEditor';
import { idOf, refOf, sameValue } from '@/components/features/admin/values/words';

import { changesWith } from './leaseRules';

/** What the editor has entered for a setting: null for its default, undefined for nothing. */
type Draft = SettingValue | null | undefined;

/** A setting that a change gave a value to, and what was entered for it before. */
interface Brought {
  id: string;
  before: Draft;
}

/**
 * The editor's `edit` and `undo`, with what goes together with a change (`changesWith`). What a
 * change brought goes back with it, but for what was set by hand since.
 */
export function useLinkedEdits(
  editor: ValueEditor,
  fields: readonly SettingField[],
  savedOf: (field: SettingField) => SavedAt,
): Pick<ValueEditor, 'edit' | 'undo'> {
  const latest = useRef({ editor, fields, savedOf });
  latest.current = { editor, fields, savedOf };
  /** By the setting whose change brought them. */
  const brought = useRef(new Map<string, Brought[]>());

  const change = useCallback((field: SettingField, to: Draft) => {
    const { editor: now, fields: known, savedOf: savedAt } = latest.current;
    const byId = (id: string) => known.find((one) => idOf(one) === id);
    const isSaved = (one: SettingField, value: SettingValue) =>
      sameValue(value, savedAt(one).value);
    /** What this change has entered so far, which the editor tells only once it is drawn again. */
    const entered = new Map<string, { draft: Draft; value: SettingValue }>();
    const at = (one: SettingField) =>
      entered.get(idOf(one)) ?? { draft: now.draftOf(one), value: now.valueOf(one) };

    /** Enters what goes together with `one` at `value`, unless both are as they are saved. */
    const bring = (one: SettingField, value: SettingValue) => {
      const sibling = (key: string) => byId(idOf({ ...refOf(one), key }));
      const along = changesWith(one, value, (key) => {
        const beside = sibling(key);
        return beside && at(beside).value;
      });
      const taken: Brought[] = [];
      for (const [key, next] of Object.entries(along)) {
        const beside = sibling(key);
        const { draft: before, value: was } = beside ? at(beside) : {};
        if (!beside || was === undefined || sameValue(was, next)) continue;
        if (isSaved(one, value) && isSaved(beside, was)) continue;
        taken.push({ id: idOf(beside), before });
        set(beside, next);
      }
      if (taken.length) brought.current.set(idOf(one), taken);
    };

    const set = (one: SettingField, draft: Draft, byHand = false) => {
      const id = idOf(one);
      const back = brought.current.get(id) ?? [];
      brought.current.delete(id);
      if (draft === undefined) now.undo(one);
      else now.edit(one, draft);
      const value = draft === undefined ? savedAt(one).value : (draft ?? one.default);
      const goesBack = isSaved(one, value);
      entered.set(id, { draft, value });
      for (const { id: other, before } of back) {
        const taken = byId(other);
        if (taken) set(taken, before);
      }
      if (byHand || !goesBack) bring(one, value);
    };

    for (const [id, taken] of brought.current) {
      const cause = byId(id);
      // One that was saved or discarded is no change any more, and nothing goes back with it.
      if (cause && now.draftOf(cause) === undefined) brought.current.delete(id);
      else
        brought.current.set(
          id,
          taken.filter((one) => one.id !== idOf(field)),
        );
    }
    set(field, to, to !== undefined);
  }, []);

  const edit = useCallback(
    (field: SettingField, to: SettingValue | null) => change(field, to),
    [change],
  );
  const undo = useCallback((field: SettingField) => change(field, undefined), [change]);
  return { edit, undo };
}
