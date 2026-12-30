'use client';

import { Fragment, useState } from 'react';

import type { ComputeConnection } from '@/lib/api/compute';

import { DETAIL_LINK, LINK_REACH } from '../../console';
import { ShownKey } from './ssh-keys/ShownKey';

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
