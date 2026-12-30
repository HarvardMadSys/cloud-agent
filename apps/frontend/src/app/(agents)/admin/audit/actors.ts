// Who did what an audit entry tells: apart from the sentences, which other pages do not need.
import type { AdminAuditActor } from '@/lib/api/admin';
import { shortId } from '@/lib/shortId';

/** What became of an account after a row was written. */
export type Since = 'closed' | 'erased' | null;

/**
 * The console calls the stored `deleted` state closed. An erased account keeps it, so erased is
 * read first.
 */
export function since(deleted = false, erased = false): Since {
  if (erased) return 'erased';
  return deleted ? 'closed' : null;
}

/** With the end of the id, because an erased account's name can belong to a new account. */
export function accountName(id: string | null, label: string | null, gone: Since = null): string {
  if (id === null) return label ?? 'an account';
  const name = `${label || 'Unnamed user'} (${shortId(id)})`;
  return gone ? `${name}, since ${gone}` : name;
}

/** The deployment's shared `ADMIN_TOKEN`: recovery access no person is attached to. */
const SHARED_TOKEN = 'admin-token';

const BREAK_GLASS: Record<string, string> = {
  [SHARED_TOKEN]: 'Shared recovery token',
  'deployment-bootstrap': 'Bootstrap command',
  'first-run-setup': 'First-run setup',
};

const SYSTEM: Record<string, string> = {
  'sandbox-deletion-worker': 'Sandbox cleanup',
  'user-deletion-sweeper': 'Deleted-chat cleanup',
  'signup-policy': 'Sign-up policy',
  'admin-emails': 'Administrator email list',
  // Approves the accounts it creates, where its settings say to do so at once.
  'sign-in-provider': 'Sign-in provider',
};

export interface AuditActor {
  label: string;
  /** A named admin token's name. */
  token?: string;
  /** No person is attached to the shared token. */
  warning?: string;
  title?: string;
  /** `alert`: access that belongs to no account; `quiet`: automation. */
  tone?: 'alert' | 'quiet';
  owner?: { name: string; id: string | null };
}

function namedToken(entry: AdminAuditActor, currentUserId: string | null | undefined): AuditActor {
  const raw = entry.actor_id ?? '';
  const token = entry.actor_token;
  const name = token?.name ?? token?.id ?? raw.replace(/^token:/, '');
  const ownerId = token?.owner_account_id ?? null;
  const owner =
    ownerId !== null && ownerId === currentUserId
      ? 'you'
      : accountName(ownerId, entry.actor_label, since(entry.actor_deleted, entry.actor_erased));
  return {
    label: `Admin token · ${name}`,
    token: name,
    title: raw,
    owner: { name: owner, id: ownerId },
  };
}

function noAccount(raw: string): AuditActor {
  if (raw === SHARED_TOKEN) {
    return {
      label: BREAK_GLASS[raw],
      warning: 'No person attached',
      title: 'The deployment’s ADMIN_TOKEN, which belongs to no person',
      tone: 'alert',
    };
  }
  const operator = raw.startsWith('operator:') ? `Operator ${raw.slice(9)}` : raw;
  return {
    label: BREAK_GLASS[raw] ?? operator,
    title: 'Access that belongs to no account',
    tone: 'alert',
  };
}

/** Access that belongs to no account is always marked. */
export function describeActor(
  entry: AdminAuditActor,
  currentUserId: string | null | undefined,
): AuditActor {
  const raw = entry.actor_id ?? '';
  const type = entry.actor_type;
  if (type === 'admin' || type === 'user') {
    const id = entry.actor_account_id;
    if (id && currentUserId && id === currentUserId) return { label: 'You', title: id };
    const gone = since(entry.actor_deleted, entry.actor_erased);
    return { label: accountName(id, entry.actor_label, gone), title: id ?? raw };
  }
  if (type === 'named_token') return namedToken(entry, currentUserId);
  if (type === 'break_glass') return noAccount(raw);
  if (type === 'service') {
    return { label: raw.replace(/^(service|admin):/, ''), title: raw, tone: 'quiet' };
  }
  if (type === 'system') return { label: SYSTEM[raw] ?? 'System', title: raw, tone: 'quiet' };
  return { label: 'Not signed in', title: raw, tone: 'quiet' };
}

/**
 * An account by its name alone, and under the pointer that with how it signs in and its ID. `shown`
 * is what the console calls the account (`useShownName`). Without it, it is what was recorded.
 */
export function describeActorByName(
  entry: AdminAuditActor,
  currentUserId: string | null | undefined,
  shown: string[] = [],
): AuditActor & { /** The person who looks at it. */ own: boolean } {
  const actor = describeActor(entry, currentUserId);
  const { actor_account_id: id, actor_type: type, actor_label: recorded } = entry;
  const own = Boolean(id) && id === currentUserId && actor.label === 'You';
  const names = shown.length === 0 && recorded ? [recorded] : shown;
  if ((type !== 'admin' && type !== 'user') || !id || names.length === 0) return { ...actor, own };
  const gone = since(entry.actor_deleted, entry.actor_erased);
  return {
    label: own ? 'You' : gone ? `${names[0]}, since ${gone}` : names[0],
    title: `${names.join(', ')} (${id})`,
    own,
  };
}
