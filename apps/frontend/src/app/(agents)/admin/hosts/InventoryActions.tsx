'use client';

// The server inventory's actions, as one group of buttons alike: Setup,
// Activity and Add server. Add server is the page's primary action while a
// server can be added. While one cannot, it takes the others' style, faded,
// and says why in a tooltip and to a screen reader; it waits without one only
// while the providers are first read.

import Link from 'next/link';
import { Tooltip } from '@/components/ui/Tooltip';
import type { ComputeCatalog } from '@/lib/api/compute';
import {} from '../console';
import { CREDENTIALS_SETUP } from './ComputeCredentials';
import { buttonClass, primaryClass } from './compute-ui';

/** The text of the notice under the inventory, and of the tooltip, when no key is set. */
export const NO_SECRET_STORE =
  'Set the compute credential encryption key, under Settings → Operations → Advanced, to add servers.';

/** What Add server says when the latest read of the providers failed. */
export const PROVIDERS_UNREAD =
  'The ways to add a server could not be read. Use Refresh resource state, below, to try again.';

/**
 * Why no server can be added now, or null when one can. `failed` is whether
 * the latest read of the providers failed: a catalog read before then may be
 * out of date, so it is not trusted. Before any read there is no reason to
 * give yet, and `undefined` says Add server waits.
 */
export function addServerBlocked(
  catalog: ComputeCatalog | null,
  failed: boolean,
): string | null | undefined {
  if (failed) return PROVIDERS_UNREAD;
  if (!catalog) return undefined;
  if (!catalog.providers.length) return 'No way to add a server is turned on for this deployment.';
  if (!catalog.secret_store_configured) return NO_SECRET_STORE;
  return null;
}

export function InventoryActions({
  active,
  blocked,
  onActivity,
  onAdd,
}: {
  /** Operations in progress or waiting for an administrator. */
  active: number;
  /** As {@link addServerBlocked} answers. */
  blocked: string | null | undefined;
  onActivity: () => void;
  onAdd: () => void;
}) {
  return (
    // Wide enough for the count, which is read last: the heading beside it must not wrap again.
    <div
      role="group"
      aria-label="Server inventory actions"
      className="flex min-w-[min(100%,20rem)] flex-wrap items-center gap-2 sm:justify-end"
    >
      {/* Server setup, accounts, SSH keys and auto-scaling are all set up in one place. */}
      <Link className={buttonClass} href={CREDENTIALS_SETUP}>
        Setup
      </Link>
      <button className={buttonClass} type="button" onClick={onActivity}>
        Activity
        {active > 0 && <span className="text-xs text-status-warning">{active} active</span>}
      </button>
      {blocked === null ? (
        <button className={primaryClass} type="button" onClick={onAdd}>
          Add server
        </button>
      ) : blocked === undefined ? (
        <button className={buttonClass} type="button" disabled>
          Add server
        </button>
      ) : (
        // Unavailable is `aria-disabled`, not `disabled`: a disabled button
        // gets neither the pointer nor focus, so its tooltip could not show.
        <Tooltip content={blocked}>
          <button className={`${buttonClass} ui-button-held`} type="button" aria-disabled="true">
            Add server
          </button>
        </Tooltip>
      )}
    </div>
  );
}
