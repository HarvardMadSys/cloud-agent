import type { ComputeProvider } from '@/lib/api/compute';
import { serverDrafts } from '@/lib/serverDrafts';

export type ServerMode = 'attach' | 'provision';
type Action = 'deploy' | 'import';

/** What was typed and chosen on Add server. None of it is a secret. */
export interface ServerDraft {
  /** Empty for the first provider. */
  providerId: string;
  /** Null for the provider's own first choice. */
  mode: ServerMode | null;
  name: string;
  /** The folder for sandboxes, null until one is typed: the place CloudLab mounts it at. */
  folder: string | null;
  /** The chosen account, or empty where there is only one. */
  account: string;
  /** The fields that were changed, by key. The others have their defaults. */
  values: Record<string, string>;
  observeOnly: boolean;
  moreOpen: boolean;
  /** The request IDs of these values. Sent again, one finds what the first try may have made. */
  requests: Partial<Record<Action, string>>;
}

export const NEW_DRAFT: ServerDraft = {
  providerId: '',
  mode: null,
  name: '',
  folder: null,
  account: '',
  values: {},
  observeOnly: false,
  moreOpen: false,
  requests: {},
};

export const firstMode = (provider: ComputeProvider): ServerMode =>
  provider.modes.includes('provision') ? 'provision' : 'attach';

type Account = string | undefined;

export const keptDraft = (account: Account) =>
  (serverDrafts.get(account) as ServerDraft | undefined) ?? NEW_DRAFT;

export const keepDraft = (account: Account, draft: ServerDraft) => serverDrafts.set(account, draft);

/**
 * Once the form is cancelled, or the server that `requestId` asked for is being added. A draft that
 * was changed since that request is of another server, and stays.
 */
export function forgetDraft(account: Account, requestId?: string) {
  if (requestId && !Object.values(keptDraft(account).requests).includes(requestId)) return;
  serverDrafts.delete(account);
}

/** The requests to add a server that were sent and not refused: the server may be there. */
export const sentRequests = new Set<string>();
