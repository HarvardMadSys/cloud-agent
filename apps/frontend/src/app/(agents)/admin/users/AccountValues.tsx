'use client';
// One account's own limit and its notes, changed as the settings are: one bar, one review and one
// save for all of them.
import { useCallback, useMemo, useRef } from 'react';

import { useT } from '@/components/providers/LocaleProvider';
import { focusSetting } from '@/components/features/admin/values/focusSetting';
import { SettingRow } from '@/components/features/admin/values/SettingRow';
import type { Save, SettingField } from '@/components/features/admin/values/types';
import {
  useValueEditor,
  type ValueEditor,
} from '@/components/features/admin/values/useValueEditor';
import { idOf } from '@/components/features/admin/values/words';
import { Section } from '@/components/ui/Section';
import type { AccountEntry } from '@/lib/api/accounts';

import { fieldsOf, savedIn, saveOver } from './accountValues';
import { accountNow } from './answer';

const NONE: SettingField[] = [];

/** The unsaved values of the account on the page. Give it to the whole page, which has the bar. */
export function useAccountValues({
  account,
  keep,
  onSaved,
}: {
  /** Null while it is read, and where there is none. */
  account: AccountEntry | null;
  /** Takes the account as it was read or saved. */
  keep: (account: AccountEntry) => void;
  /** The account may have changed. */
  onSaved: () => void;
}): ValueEditor {
  const t = useT();
  const latest = useRef({ account, keep, onSaved });
  latest.current = { account, keep, onSaved };
  const kept = useCallback((read: AccountEntry) => {
    if (latest.current.account?.id === read.id) latest.current.keep(read);
  }, []);

  const shown = account && {
    id: account.id,
    erased_at: account.erased_at,
    capped: Boolean(account.running_turns),
  };
  const key = JSON.stringify(shown);
  // The same fields for as long as they are of the same account.
  // eslint-disable-next-line react-hooks/exhaustive-deps
  const fields = useMemo(() => (account ? fieldsOf(account, t) : NONE), [key, t]);
  const savedOf = useCallback(
    (field: SettingField) =>
      account ? savedIn(account, field.key) : { value: field.default, revision: 0 },
    [account],
  );

  const save: Save = async (changes, note) => {
    // Undo may be pressed on another page than the one it was offered on.
    const id = changes[0].document;
    const { account: open } = latest.current;
    const from = open?.id === id ? open : await accountNow(id);
    if (!from) return { failed: t('adminAccounts.lost.unread') };
    try {
      return await saveOver(from, changes, note, kept, t);
    } finally {
      latest.current.onSaved();
    }
  };
  const readAgain = async ({ document, key: field }: SettingField) => {
    const read = await accountNow(document);
    if (!read) throw new Error(t('adminAccounts.lost.unread'));
    kept(read);
    return savedIn(read, field);
  };
  return useValueEditor({
    fields,
    savedOf,
    save,
    readAgain,
    onShow: (field) => focusSetting(idOf(field)),
  });
}

function Rows({
  editor,
  account,
  fields,
}: {
  editor: ValueEditor;
  account: AccountEntry;
  fields: SettingField[];
}) {
  return fields.map((field) => {
    const { value, everyServer, own } = savedIn(account, field.key);
    return (
      <SettingRow
        key={idOf(field)}
        field={field}
        value={value}
        everyServer={everyServer}
        own={own}
        draft={editor.draftOf(field)}
        refusal={editor.refusalAt(field)}
        id={`account-${field.key}`}
        onChange={editor.edit}
        onUndo={editor.undo}
        onKeep={editor.keepHere}
      />
    );
  });
}

/** The rows, by the group that each names in its path. */
export function AccountValues({ editor, account }: { editor: ValueEditor; account: AccountEntry }) {
  const groups = [...new Set(editor.fields.map(({ path }) => path[0]))];
  return groups.map((group) => (
    <Section key={group} title={group}>
      <div className="-mt-2">
        <Rows
          editor={editor}
          account={account}
          fields={editor.fields.filter(({ path }) => path[0] === group)}
        />
      </div>
    </Section>
  ));
}
