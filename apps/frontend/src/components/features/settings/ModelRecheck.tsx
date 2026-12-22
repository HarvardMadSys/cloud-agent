'use client';

import { useT } from '@/components/providers';
import {
  CHECK_LIMIT,
  CONNECTION_CHANGED,
  VERIFICATION_FAILED,
  type ModelStatus,
} from '@/lib/api/modelConnections';
import { APIError } from '@/lib/utils/errors';

/**
 * Whether a model's row offers Re-check: some agent cannot use it, or an API's
 * check could not tell whether it works (`failed`), which leaves an agent on
 * the helper instead of its own API. A check that could not finish (the
 * provider rate limited it, it timed out, met a 5xx, or the stream broke off)
 * may pass the next time (#1685); a re-check of any other finds out whether
 * the provider changed.
 */
export function canRecheck(status: ModelStatus): boolean {
  return (
    !status.runtimes.length ||
    Object.keys(status.unavailable ?? {}).length > 0 ||
    Object.values(status.protocols).some((result) => result?.status === 'failed')
  );
}

export type RecheckError =
  | 'connections.recheckUnusable'
  | 'connections.recheckLimited'
  | 'connections.recheckChanged'
  | 'connections.recheckFailed';

/** What a refused re-check says. Nothing was changed, whatever the reason. */
export function recheckFailure(cause: unknown): RecheckError {
  const code = cause instanceof APIError ? cause.code : undefined;
  if (code === VERIFICATION_FAILED) return 'connections.recheckUnusable';
  if (code === CHECK_LIMIT) return 'connections.recheckLimited';
  if (code === CONNECTION_CHANGED) return 'connections.recheckChanged';
  return 'connections.recheckFailed';
}

/**
 * One model's Re-check: runs its checks again with the connection's saved
 * key. Waiting, not disabled, while the card works (`busy`): a browser takes
 * focus from a disabled button, and this one may just have been pressed.
 */
export function RecheckButton({
  model,
  rechecking,
  busy,
  focus,
  onRecheck,
}: {
  model: string;
  /** Whether this model's re-check is running. */
  rechecking: boolean;
  busy: boolean;
  focus: string;
  onRecheck: () => void;
}) {
  const t = useT();
  return (
    <button
      type="button"
      data-focus={focus}
      // The row shows the model; the button's name says which it checks.
      aria-label={t(rechecking ? 'connections.recheckingModel' : 'connections.recheckModel', {
        model,
      })}
      title={t('connections.recheckHint')}
      className="ui-button ui-button-secondary min-h-8 aria-disabled:cursor-not-allowed aria-disabled:opacity-50 [@media(pointer:coarse)]:min-h-11"
      aria-disabled={busy}
      onClick={() => {
        if (!busy) onRecheck();
      }}
    >
      {t(rechecking ? 'connections.rechecking' : 'connections.recheck')}
    </button>
  );
}
