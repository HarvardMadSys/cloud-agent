import type { ComputeProvider } from '@/lib/api/compute';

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
  /** The request ID that was last sent to add a server. */
  sent: string | null;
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
  sent: null,
};

export const firstMode = (provider: ComputeProvider): ServerMode =>
  provider.modes.includes('provision') ? 'provision' : 'attach';

type Account = string | undefined;

/** For as long as the tab is open: a look at the settings loses nothing that was typed. */
let kept: { account: Account; draft: ServerDraft } | null = null;

export const keptDraft = (account: Account): ServerDraft =>
  kept?.account === account && kept ? kept.draft : NEW_DRAFT;

export function keepDraft(account: Account, draft: ServerDraft) {
  kept = { account, draft };
}

/** Once the server is being added, or the form is cancelled. */
export function forgetDraft() {
  kept = null;
}
