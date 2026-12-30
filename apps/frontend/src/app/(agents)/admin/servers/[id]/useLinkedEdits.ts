import { useCallback, useRef } from 'react';

import type { SavedAt, SettingField, SettingValue } from '@/components/features/admin/values/types';
import type { ValueEditor } from '@/components/features/admin/values/useValueEditor';
import { idOf, refOf, sameValue } from '@/components/features/admin/values/words';

import { changesWith } from './leaseRules';

/** A setting that a change gave a value to, and the value that it had before. */
interface Brought {
  id: string;
  before: SettingValue;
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

  const change = useCallback((field: SettingField, to: SettingValue, enter: () => void) => {
    const { editor: now, fields: known } = latest.current;
    const byId = (id: string) => known.find((one) => idOf(one) === id);
    /** What this change has entered so far, which the editor tells only once it is drawn again. */
    const entered = new Map<string, SettingValue>();
    const valueOf = (one: SettingField) => entered.get(idOf(one)) ?? now.valueOf(one);

    const set = (one: SettingField, value: SettingValue, put = () => now.edit(one, value)) => {
      const id = idOf(one);
      const back = brought.current.get(id) ?? [];
      brought.current.delete(id);
      put();
      entered.set(id, value);
      for (const { id: other, before } of back) {
        const at = byId(other);
        if (at) set(at, before);
      }
      const sibling = (key: string) => byId(idOf({ ...refOf(one), key }));
      const along = changesWith(one, value, (key) => {
        const at = sibling(key);
        return at && valueOf(at);
      });
      const taken: Brought[] = [];
      for (const [key, next] of Object.entries(along)) {
        const at = sibling(key);
        const before = at && valueOf(at);
        if (!at || before === undefined || sameValue(before, next)) continue;
        taken.push({ id: idOf(at), before });
        set(at, next);
      }
      if (taken.length) brought.current.set(id, taken);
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
    set(field, to, enter);
  }, []);

  const edit = useCallback(
    (field: SettingField, to: SettingValue | null) =>
      change(field, to ?? field.default, () => latest.current.editor.edit(field, to)),
    [change],
  );
  const undo = useCallback(
    (field: SettingField) =>
      change(field, latest.current.savedOf(field).value, () => latest.current.editor.undo(field)),
    [change],
  );
  return { edit, undo };
}
