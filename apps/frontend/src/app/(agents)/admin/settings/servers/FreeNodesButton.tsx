'use client';

import { useCallback, useRef, useState } from 'react';

import type { SettingField, SettingValue } from '@/components/features/admin/values/types';
import { Button } from '@/components/ui/Button';
import { DialogFrame } from '@/components/ui/DialogFrame';
import { PartWaiting } from '@/components/ui/PartWaiting';
import { onDemand } from '@/lib/onDemand';

const FreeNodeTypes = onDemand(
  () => import('./FreeNodeTypes').then((module) => module.FreeNodeTypes),
  ({ onClose }, waiting) => (
    <DialogFrame title="Free node types" size="3xl" closeLabel="Close" onClose={onClose} lang="en">
      <PartWaiting {...waiting} />
    </DialogFrame>
  ),
);

/** Opens the table of the node types that CloudLab has free, from which a list is made. */
export function FreeNodesButton({
  field,
  value,
  onChange,
}: {
  /** The setting that holds the list. */
  field: SettingField;
  /** What it is, or is to be. */
  value: SettingValue | undefined;
  onChange: (field: SettingField, to: SettingValue) => void;
}) {
  const [open, setOpen] = useState(false);
  const latest = useRef({ field, onChange });
  latest.current = { field, onChange };
  // Every row of the table is drawn again when it changes.
  const change = useCallback(
    (chosen: string[]) => latest.current.onChange(latest.current.field, chosen),
    [],
  );
  return (
    <>
      <Button size="sm" look="ghost" className="ui-ghost-end" onClick={() => setOpen(true)}>
        Free nodes
      </Button>
      {open ? (
        <FreeNodeTypes
          chosen={Array.isArray(value) ? value : []}
          onChange={change}
          onClose={() => setOpen(false)}
        />
      ) : null}
    </>
  );
}
