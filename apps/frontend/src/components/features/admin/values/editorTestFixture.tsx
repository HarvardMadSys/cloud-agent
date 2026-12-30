import { useCallback, useState } from 'react';
import { vi } from 'vitest';

import { ToastProvider } from '@/components/providers/ToastProvider';

import { SettingRow } from './SettingRow';
import type { Change, Save, SaveOutcome, SettingField, SettingValue } from './types';
import { useValueEditor, type ValueEditorOptions } from './useValueEditor';
import { ValueEditing } from './ValueEditing';
import type { ConsequenceCounts } from './ValueReview';
import { idOf } from './words';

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

export type Values = Record<string, SettingValue | undefined>;

/** Saves as a server would, unless `answers` holds another outcome. */
export function saver(answers: SaveOutcome[] = []) {
  const sent: { changes: Change[]; note: string }[] = [];
  const store: { set?: (changes: Change[]) => number } = {};
  const save = vi.fn<Save>(async (changes, note) => {
    sent.push({ changes, note });
    const answer = answers.shift();
    if (answer) return answer;
    const revision = store.set?.(changes) ?? 1;
    return { saved: [{ document: 'settings', revision }] };
  });
  return { save, sent, store, answers };
}

const NONE: Values = {};

/** An editor of `fields` with everything a page of settings gives it. */
export function Editor({
  fields,
  initial,
  server,
  everyServer = NONE,
  counts,
  takesNote,
  theirs = { turns: 12 },
  defaults,
  ...options
}: {
  fields: SettingField[];
  initial: Values;
  server: ReturnType<typeof saver>;
  /** What every server has: the editor is of one server, whose own values are `initial`. */
  everyServer?: Values;
  counts?: ConsequenceCounts;
  takesNote?: boolean;
  /** What somebody else saves. */
  theirs?: Values;
  /** The revision of the defaults: a setting with `defaultOf` follows them until it has a value. */
  defaults?: number;
} & Partial<ValueEditorOptions>) {
  const [{ values, revision }, setSaved] = useState({ values: initial, revision: 1 });
  const setValues = (next: (all: Values) => Values) =>
    setSaved((all) => ({ values: next(all.values), revision: all.revision + 1 }));
  // The same until something is saved, as the pages have it.
  const savedOf = useCallback(
    (one: SettingField) => ({
      value: values[one.key] ?? everyServer[one.key] ?? one.default,
      revision,
      everyServer: everyServer[one.key],
      own: values[one.key] !== undefined,
      followsDefault: (one.defaultOf && values[one.key] === undefined) || undefined,
      defaults,
    }),
    [values, revision, everyServer, defaults],
  );
  server.store.set = (changes) => {
    setValues((all) => ({
      ...all,
      ...Object.fromEntries(
        changes.map(({ key, to }) => {
          const of = fields.find((one) => one.key === key)!;
          const secret = of.kind === 'secret' && to !== null;
          return [key, secret ? true : (to ?? undefined)];
        }),
      ),
    }));
    return revision + 1;
  };
  const editor = useValueEditor({ fields, savedOf, save: server.save, ...options });
  return (
    <div lang="en">
      <ToastProvider />
      <button type="button" onClick={() => setValues((all) => ({ ...all, ...theirs }))}>
        Somebody else saves
      </button>
      {editor.fields.map((one) => (
        <SettingRow
          key={idOf(one)}
          field={one}
          value={savedOf(one).value}
          everyServer={savedOf(one).everyServer}
          own={savedOf(one).own}
          draft={editor.draftOf(one)}
          followsDefault={savedOf(one).followsDefault}
          refusal={editor.refusalAt(one)}
          needs={editor.needsAt(one)}
          secret={editor.secretFor(one)}
          onShow={editor.show}
          id={`control-${one.key}`}
          link={`https://agent.example.org/admin/settings#control-${one.key}`}
          onChange={editor.edit}
          onUndo={editor.undo}
          onKeep={editor.keepHere}
        />
      ))}
      <ValueEditing editor={editor} counts={counts} takesNote={takesNote} />
    </div>
  );
}
