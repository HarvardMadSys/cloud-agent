import { useState } from 'react';
import { vi } from 'vitest';

import { ToastProvider } from '@/components/providers/ToastProvider';

import { SettingRow } from './SettingRow';
import type { Change, Save, SaveOutcome, SettingField, SettingValue } from './types';
import { useValueEditor, type ValueEditorOptions } from './useValueEditor';
import { ValueEditing } from './ValueEditing';
import type { ConsequenceCounts } from './ValueReview';
import { idOf, valueWithout } from './words';

export const field = (
  key: string,
  kind: SettingField['kind'],
  over: Partial<SettingField> = {},
): SettingField => ({
  document: 'settings',
  key,
  label: key,
  path: ['Tasks', 'Limits'],
  kind,
  default: kind === 'number' ? 0 : kind === 'boolean' || kind === 'secret' ? false : '',
  ...over,
});

export type Values = Record<string, SettingValue>;

/** Saves as a server would, unless `answers` holds another outcome. */
export function saver(answers: SaveOutcome[] = []) {
  const sent: { changes: Change[]; note: string }[] = [];
  const store: { set?: (changes: Change[]) => void } = {};
  const save = vi.fn<Save>(async (changes, note) => {
    sent.push({ changes, note });
    const answer = answers.shift();
    if (answer) return answer;
    store.set?.(changes);
    return { saved: [{ document: 'settings', revision: sent.length }] };
  });
  return { save, sent, store, answers };
}

/** An editor of `fields` with everything a page of settings gives it. */
export function Editor({
  fields,
  initial,
  server,
  everyServer = {},
  counts,
  takesNote,
  ...options
}: {
  fields: SettingField[];
  initial: Values;
  server: ReturnType<typeof saver>;
  everyServer?: Values;
  counts?: ConsequenceCounts;
  takesNote?: boolean;
} & Partial<ValueEditorOptions>) {
  const [values, setValues] = useState(initial);
  const savedOf = (one: SettingField) => ({
    value: values[one.key] ?? one.default,
    everyServer: everyServer[one.key],
  });
  server.store.set = (changes) =>
    setValues((all) => ({
      ...all,
      ...Object.fromEntries(
        changes.map(({ key, to }) => {
          const of = fields.find((one) => one.key === key)!;
          const secret = of.kind === 'secret' && to !== null;
          return [key, secret ? true : (to ?? valueWithout(of, savedOf(of)))];
        }),
      ),
    }));
  const editor = useValueEditor({ fields, savedOf, save: server.save, ...options });
  return (
    <div lang="en">
      <ToastProvider />
      <button type="button" onClick={() => setValues((all) => ({ ...all, turns: 12 }))}>
        Somebody else saves
      </button>
      {editor.fields.map((one) => (
        <SettingRow
          key={idOf(one)}
          field={one}
          value={savedOf(one).value}
          everyServer={savedOf(one).everyServer}
          draft={editor.draftOf(one)}
          refusal={editor.refusalAt(one)}
          id={`control-${one.key}`}
          link={`https://agent.example.org/admin/settings#control-${one.key}`}
          onChange={editor.edit}
          onUndo={editor.undo}
        />
      ))}
      <ValueEditing editor={editor} counts={counts} takesNote={takesNote} />
    </div>
  );
}
