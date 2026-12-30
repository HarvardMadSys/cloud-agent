'use client';

import { useState } from 'react';

/**
 * What to call the thing that a link holds a list to, where the list's own rows tell. It is
 * `pending` until they were read once, and a name once told stays while other rows are read.
 */
export function useLinkedName(
  id: string | null,
  {
    read,
    name,
  }: {
    /** Whether the rows were read, or could not be. */
    read: boolean;
    /** Null where no row tells. */
    name: string | null;
  },
): { name: string | null; pending: boolean } {
  const [told, setTold] = useState<{ id: string; name: string | null } | null>(null);
  const known = told?.id === id ? told : null;
  if (id !== null && read && (known === null || (name !== null && name !== known.name)))
    setTold({ id, name });
  return { name: known?.name ?? null, pending: id !== null && known === null };
}
