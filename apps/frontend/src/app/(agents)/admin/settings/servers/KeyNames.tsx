'use client';

import { Fragment, useState } from 'react';

import { Drawer } from '@/components/ui/Drawer';
import { PartWaiting } from '@/components/ui/PartWaiting';
import type { ComputeConnection } from '@/lib/api/compute';
import { onDemand, useLoadWhen } from '@/lib/onDemand';

import { DETAIL_LINK, LINK_REACH } from '../../console';

const ShownKey = onDemand(
  () => import('./ssh-keys/ShownKey').then((module) => module.ShownKey),
  ({ sshKey, onClose }, waiting) => (
    <Drawer title={sshKey.name} description="SSH key" onClose={onClose} lang="en">
      <PartWaiting {...waiting} />
    </Drawer>
  ),
);

/**
 * SSH keys by name. Each opens what a machine needs to accept it over the page, so that what is not
 * saved on the page stays.
 */
export function KeyNames({
  keys,
  nameOf = ({ name }) => name,
  onDenied,
}: {
  keys: readonly ComputeConnection[];
  nameOf?: (key: ComputeConnection) => string;
  onDenied: (cause: unknown) => void;
}) {
  const [shown, setShown] = useState<string | null>(null);
  useLoadWhen(keys.length > 0, ShownKey);
  const sshKey = keys.find(({ id }) => id === shown);
  return (
    <>
      {keys.map((key, index) => (
        <Fragment key={key.id}>
          {index ? ', ' : null}
          <button
            type="button"
            aria-haspopup="dialog"
            onClick={() => setShown(key.id)}
            className={`max-w-full text-right [overflow-wrap:anywhere] ${DETAIL_LINK} ${LINK_REACH}`}
          >
            {nameOf(key)}
          </button>
        </Fragment>
      ))}
      {sshKey ? (
        <ShownKey sshKey={sshKey} onDenied={onDenied} onClose={() => setShown(null)} />
      ) : null}
    </>
  );
}
