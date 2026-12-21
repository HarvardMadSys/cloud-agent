// How the admin team pages say that someone in a team can no longer use
// Agent: the account's own state, shown in place of the plain membership. A
// team whose owner cannot use Agent is flagged, since only the owner can
// appoint or remove admins, transfer the team or delete it.

import Link from 'next/link';

import type { AccountStanding, AdminTeamDetail, AdminTeamSummary } from '@/lib/api/adminTeams';

type Unusable = Exclude<AccountStanding, 'active'>;

/** What each standing but active is called. */
export const STANDING_LABELS: Record<Unusable, string> = {
  suspended: 'Suspended',
  deleted: 'Deleted',
  access_withdrawn: 'Access withdrawn',
  no_access: 'No Agent access',
};

const OWNER_SENTENCES: Record<Unusable, string> = {
  suspended: 'The owner’s account is suspended.',
  deleted: 'The owner’s account is deleted.',
  access_withdrawn: 'The owner’s Agent access was withdrawn.',
  no_access:
    'The owner cannot use Agent: their application is not approved, or their identity is not verified.',
};

/** The hover text of an owner's standing in the team list. */
export const OWNER_HINT =
  'The owner cannot use Agent. Only the owner can appoint or remove admins, transfer ownership or delete the team.';

/** Whether the standing keeps the account from acting in its team; one not read says nothing. */
export function cannotAct(standing: AccountStanding | null | undefined): standing is Unusable {
  return standing != null && standing !== 'active';
}

/** The account's standing as a warning pill, or nothing while it may use Agent. */
export function StandingPill({
  standing,
  title,
}: {
  standing: AccountStanding | null | undefined;
  title?: string;
}) {
  if (!cannotAct(standing)) return null;
  return (
    <span
      title={title}
      className="inline-flex shrink-0 items-center rounded-full bg-status-warning/10 px-2 py-0.5 text-xs font-medium text-status-warning ring-1 ring-inset ring-status-warning/25"
    >
      {STANDING_LABELS[standing]}
    </span>
  );
}

/** The owner's standing, for a team still active: a deleted team needs no owner. */
export function OwnerStanding({ team, title }: { team: AdminTeamSummary; title?: string }) {
  if (team.state !== 'active') return null;
  return <StandingPill standing={team.owner_standing} title={title} />;
}

/**
 * What a team page says when its owner cannot use Agent: what only the owner
 * can do, whether an admin can still run the team, and, for a deleted owner,
 * where an administrator hands the team to a member. Nothing before the team
 * is read.
 */
export function OwnerNotice({ detail }: { detail: AdminTeamDetail | null }) {
  if (!detail) return null;
  const { team } = detail;
  const standing = team.owner_standing;
  if (team.state !== 'active' || !cannotAct(standing)) return null;
  // An admin whose account was not read may still run the team, so only
  // admins known to be unable to use Agent count as unable.
  const adminMayAct = detail.members.some(
    (member) => member.state === 'active' && member.role === 'admin' && !cannotAct(member.standing),
  );
  return (
    <div className="mt-6 space-y-1 rounded-xl border border-status-warning/20 bg-status-warning/5 px-4 py-3 text-sm text-foreground">
      <p>
        <span className="font-medium">{OWNER_SENTENCES[standing]}</span> Only the owner can appoint
        or remove admins, transfer ownership or delete the team.
      </p>
      {!adminMayAct && (
        <p>
          No team admin can use Agent either, so nobody can manage its links, join requests, members
          or environments.
        </p>
      )}
      {standing === 'deleted' && (
        <p>
          <Link
            href={`/admin/users/${encodeURIComponent(team.owner.user_id)}`}
            className="ui-focus-ring rounded font-medium text-accent hover:underline"
          >
            Open the owner’s account
          </Link>{' '}
          to hand the team to one of its members.
        </p>
      )}
    </div>
  );
}
