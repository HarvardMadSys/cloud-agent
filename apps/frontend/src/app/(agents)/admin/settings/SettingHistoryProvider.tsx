'use client';

import { useEffect, useMemo, useState, type ReactNode } from 'react';

import { focusSetting } from '@/components/features/admin/values/focusSetting';
import type { SavedAt, SettingField } from '@/components/features/admin/values/types';
import type { ValueEditor } from '@/components/features/admin/values/useValueEditor';
import { idOf } from '@/components/features/admin/values/words';
import { Bone } from '@/components/ui/Bone';
import { Drawer } from '@/components/ui/Drawer';
import { PartWaiting } from '@/components/ui/PartWaiting';
import { onDemand } from '@/lib/onDemand';

import type { ServerChoices } from './catalogue';
import { placeOf } from './recorded';
import { RowHistoryContext, type RowHistory } from './rowHistory';
import type { PageRead } from './SettingHistory';

/** The values that the rows in it show, and their editor. */
interface Shown extends PageRead {
  catalogue: { fields: SettingField[] };
  savedOf: (field: SettingField) => SavedAt;
  editor: Pick<ValueEditor, 'edit'>;
}

const SettingHistory = onDemand(
  () => import('./SettingHistory').then((module) => module.SettingHistory),
  ({ field, onClose }, waiting) => (
    <Drawer
      title={field.label}
      description={field.path.join(' › ')}
      onClose={onClose}
      backCloses
      standIn
      lang="en"
    >
      <PartWaiting {...waiting} />
    </Drawer>
  ),
);

/** It comes with the drawer, for whose button it stands over. */
const LastChange = onDemand(
  () =>
    import('./SettingHistory').then((module) => {
      SettingHistory.provide(module.SettingHistory);
      return module.LastChange;
    }),
  ({ reading }, { failed }) => (failed ? 'Could not be read' : reading),
);

const READING = (
  <>
    <span className="sr-only">Loading…</span>
    <Bone className="my-[5px] h-2.5 w-36" />
  </>
);

/** Gives the rows in it their history, which opens over the page. */
export function SettingHistoryProvider({
  settings: { catalogue, editor, savedOf, failed, readAgain },
  servers,
  onDenied,
  children,
}: {
  settings: Shown;
  servers: ServerChoices;
  onDenied: (cause: unknown) => void;
  children: ReactNode;
}) {
  const [shown, setShown] = useState<SettingField | null>(null);
  /** The setting that got an earlier value, until its row has the focus. */
  const [used, setUsed] = useState<string | null>(null);
  const rows = useMemo(
    (): RowHistory => ({
      open: setShown,
      // One line, as wide as the notes get, so that they do not move when it arrives.
      lastChange: (field) => (
        <span className="block min-w-[11.875rem]">
          <LastChange place={placeOf(field)} reading={READING} />
        </span>
      ),
    }),
    [],
  );
  // After the drawer has given it back to where it was opened from.
  useEffect(() => {
    if (used === null) return;
    focusSetting(used);
    setUsed(null);
  }, [used]);
  const field = shown && (catalogue.fields.find((one) => idOf(one) === idOf(shown)) ?? shown);
  return (
    <RowHistoryContext.Provider value={rows}>
      {children}
      {field ? (
        <SettingHistory
          key={idOf(field)}
          field={field}
          saved={savedOf(field)}
          servers={servers}
          page={{ failed, readAgain }}
          onUse={(value) => {
            editor.edit(field, value);
            setShown(null);
            setUsed(idOf(field));
          }}
          onDenied={onDenied}
          onClose={() => setShown(null)}
        />
      ) : null}
    </RowHistoryContext.Provider>
  );
}
