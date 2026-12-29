'use client';

import { ConfirmInline } from '@/components/ui/ConfirmInline';
import { CopyButton } from '@/components/ui/CopyButton';
import { ErrorText } from '@/components/ui/ErrorText';
import { useEffect, useId, useRef, useState, type ReactNode } from 'react';
import { useLocale, useT } from '@/components/providers';
import { useSignedInAccount } from '@/components/providers/AuthProvider';
import { SettingsGroup, SettingsRow, SettingsSection } from '@/components/features/settings/layout';
import { manages, teamDetails } from '@/components/features/settings/settingsReads';
import { Badge } from '@/components/ui/Badge';
import { StatusText, type StatusTone } from '@/components/ui/StatusText';
import { RowMenu } from '@/components/ui/RowMenu';
import {
  createInvitation,
  decideJoinRequest,
  deleteTeam,
  invitationLink,
  leaveTeam,
  newRequestKey,
  removeMember,
  renameTeam,
  revokeInvitation,
  setTeamMemberRole,
  transferOwnership,
  type Team,
  type TeamInvitation,
  type TeamPerson,
} from '@/lib/api/teams';
import { useAction } from '@/lib/useAction';
import { APIError } from '@/lib/utils/errors';
import { RetryNotice } from '@/components/ui/RetryNotice';
import { LoadingLine } from '@/components/ui/LoadingLine';
import { useTeamRead } from './useTeamRead';
import {
  DANGER,
  DETAILS,
  GHOST,
  INPUT,
  SECONDARY,
  formatTeamTime,
  teamErrorMessage,
} from './teamUi';

interface CreatedLink {
  invitationId: string;
  url: string;
}

/**
 * The new link while it can still be used: not once its invitation is revoked, used or expired. An
 * invitation missing from the list was created after the list was read.
 */
function workingLink(created: CreatedLink | null, invitations?: TeamInvitation[]): string | null {
  if (!created) return null;
  const invitation = invitations?.find(({ id }) => id === created.invitationId);
  return !invitation || invitation.status === 'open' ? created.url : null;
}

type MemberAction = 'remove' | 'transfer' | 'promote' | 'demote';

type Confirming = { kind: MemberAction; userId: string } | { kind: 'leave' | 'delete' } | null;

/** Whether a team is no longer the reader's to see, or to run. */
const refuses = (cause: unknown) =>
  cause instanceof APIError && (cause.code === 'forbidden' || cause.code === 'not_found');

/** Why the last change failed, and that the details could not be read again. */
function Problems({ error, children }: { error: string | null; children: ReactNode }) {
  if (!error && !children) return null;
  return (
    <div className="mb-4 space-y-3 last:mb-0">
      {error ? (
        <ErrorText role="alert" className="text-[13px] leading-5">
          {error}
        </ErrorText>
      ) : null}
      {children}
    </div>
  );
}

/** A team's details, null where they may not be shown. */
function useDetails(team: Team, onRefused: () => void, onRetried: () => void) {
  const account = useSignedInAccount();
  const manager = manages(team);
  const read = useTeamRead(teamDetails, [team.id, manager], onRetried);
  // The reader has one role at a time: what was read in the other is older than this, and is not to
  // take its place when the role changes back.
  useEffect(() => teamDetails.forget(account, team.id, !manager), [account, team.id, manager]);
  const refused = refuses(read.error);
  // A team read as another role shows what was read before, until its answer.
  const [last, setLast] = useState(read.data);
  const gone = read.outdated || refused || (read.data === null && read.error !== null);
  const details = gone ? null : (read.data ?? last);
  if (details !== last) setLast(details);

  // The role or membership this team was opened with is out of date: re-read the list, since a
  // retry here would ask again as that role.
  const told = useRef<unknown>(null);
  useEffect(() => {
    if (!refused || told.current === read.error) return;
    told.current = read.error;
    onRefused();
  }, [refused, read.error, onRefused]);

  return { read, details };
}

export function TeamDetails({
  team,
  onChanged,
  onRetried,
}: {
  team: Team;
  /** The list of teams may have changed too. */
  onChanged: () => void;
  /** Retry has read the team, and its button is gone. */
  onRetried: () => void;
}) {
  const t = useT();
  const owner = team.role === 'owner';
  const manager = manages(team);
  const { read, details } = useDetails(team, onChanged, onRetried);
  const { busy, error, run: send } = useAction((cause) => teamErrorMessage(t, cause));
  const [confirming, setConfirming] = useState<Confirming>(null);
  const [newLink, setNewLink] = useState<CreatedLink | null>(null);
  const link = workingLink(newLink, details?.invitations);
  const [linkLost, setLinkLost] = useState(false);
  const inviteKey = useRef(newRequestKey());

  /**
   * Run one change, then re-read this team and, when asked, the team list. A change that ends the
   * reader's role here re-reads only the list: asked again as that role, the team would answer 404
   * or 403.
   */
  const run = (
    action: () => Promise<unknown>,
    { teamChanged = false, ownRoleChanged = false } = {},
  ) =>
    send(async () => {
      let stale = teamChanged || ownRoleChanged;
      try {
        await action();
        // Also where this team has been closed meanwhile, and nothing here reads it again.
        if (ownRoleChanged) read.forget();
        else void read.changed();
      } catch (cause) {
        // A refusal can mean the page is stale; show what is true now.
        void read.refresh();
        stale = true;
        throw cause;
      } finally {
        setConfirming(null);
        if (stale) onChanged();
      }
    });

  const unread =
    read.error !== null ? (
      <RetryNotice
        className="text-sm"
        message={t('teams.loadFailed')}
        busy={read.refreshing}
        onRetry={() => void read.retry()}
      />
    ) : null;
  const problems = <Problems error={error}>{unread}</Problems>;
  if (details === null) {
    if (error || unread) return problems;
    return <LoadingLine className="text-[13px] leading-5">{t('teams.loading')}</LoadingLine>;
  }

  const { members, requests, invitations } = details;
  return (
    <div aria-busy={busy}>
      {problems}

      <SettingsSection title={t('teams.members.title')} className="!mt-0">
        <SettingsGroup as="ul" rows={members.map((member) => member.user_id)}>
          {members.map((member) => {
            const name = nameOf(member);
            // The owner changes roles and hands the team over; an admin only removes ordinary
            // members.
            const actions: { action: MemberAction; label: string }[] = [];
            if (member.role !== 'owner' && owner) {
              actions.push(
                member.role === 'admin'
                  ? { action: 'demote', label: t('teams.members.revokeAdmin') }
                  : { action: 'promote', label: t('teams.members.makeAdmin') },
                { action: 'transfer', label: t('teams.members.makeOwner') },
                { action: 'remove', label: t('teams.members.remove') },
              );
            }
            const removable = !owner && manager && member.role === 'member';
            const asked =
              confirming && 'userId' in confirming && confirming.userId === member.user_id
                ? confirming
                : null;
            return (
              <SettingsRow
                as="li"
                key={member.user_id}
                title={<Person person={member} />}
                details={
                  asked ? (
                    <ConfirmInline
                      className={DETAILS}
                      title={t(MEMBER_ACTIONS[asked.kind].title, { name })}
                      cancelLabel={t('teams.cancel')}
                      confirmLabel={t(MEMBER_ACTIONS[asked.kind].label)}
                      busy={busy}
                      onCancel={() => setConfirming(null)}
                      onConfirm={() =>
                        run(
                          () => {
                            if (asked.kind === 'transfer') {
                              return transferOwnership(team, member.user_id);
                            }
                            if (asked.kind === 'remove') {
                              return removeMember(team.id, member.user_id);
                            }
                            return setTeamMemberRole(
                              team,
                              member.user_id,
                              asked.kind === 'promote' ? 'admin' : 'member',
                            );
                          },
                          { teamChanged: true, ownRoleChanged: asked.kind === 'transfer' },
                        )
                      }
                    >
                      {t(MEMBER_ACTIONS[asked.kind].help)}
                    </ConfirmInline>
                  ) : null
                }
              >
                <StatusText dot={false}>{t(`teams.role.${member.role}`)}</StatusText>
                {removable ? (
                  <button
                    type="button"
                    className={`${GHOST} ${actions.length ? '' : 'ui-ghost-end'}`}
                    disabled={busy}
                    onClick={() => setConfirming({ kind: 'remove', userId: member.user_id })}
                  >
                    {t('teams.members.remove')}
                  </button>
                ) : null}
                {actions.length ? (
                  <RowMenu
                    label={t('teams.members.more', { name })}
                    items={actions.map(({ action, label }) => ({
                      label,
                      destructive: action === 'remove',
                      onSelect: () => setConfirming({ kind: action, userId: member.user_id }),
                    }))}
                    width={192}
                    disabled={busy}
                  />
                ) : null}
              </SettingsRow>
            );
          })}
        </SettingsGroup>
      </SettingsSection>

      {manager ? (
        <SettingsSection title={t('teams.requests.title')}>
          <SettingsGroup as="ul" rows={requests.map((request) => request.id)}>
            {requests.length === 0 ? (
              <SettingsRow as="li" description={t('teams.requests.empty')} />
            ) : (
              requests.map((request) => (
                <SettingsRow as="li" key={request.id} title={<Person person={request} />}>
                  <button
                    type="button"
                    className={`${GHOST} ui-button-held`}
                    aria-disabled={busy}
                    onClick={() => run(() => decideJoinRequest(team.id, request.id, false))}
                  >
                    {t('teams.requests.decline')}
                  </button>
                  <button
                    type="button"
                    className={`${SECONDARY} ui-button-held`}
                    aria-disabled={busy}
                    onClick={() =>
                      run(() => decideJoinRequest(team.id, request.id, true), {
                        teamChanged: true,
                      })
                    }
                  >
                    {t('teams.requests.approve')}
                  </button>
                </SettingsRow>
              ))
            )}
          </SettingsGroup>
        </SettingsSection>
      ) : null}

      {manager ? (
        <SettingsSection
          title={t('teams.invitations.title')}
          about={t('teams.invitations.help')}
          action={
            <button
              type="button"
              className={`${GHOST} ui-ghost-end ui-button-held`}
              aria-disabled={busy}
              onClick={() =>
                run(async () => {
                  setNewLink(null);
                  setLinkLost(false);
                  const created = await createInvitation(team.id, inviteKey.current);
                  inviteKey.current = newRequestKey();
                  if (created.token) {
                    setNewLink({
                      invitationId: created.invitation.id,
                      url: invitationLink(created.token),
                    });
                  } else setLinkLost(true);
                })
              }
            >
              {t('teams.invitations.create')}
            </button>
          }
        >
          <SettingsGroup
            as="ul"
            rows={[...(link ? ['link'] : []), ...invitations.map((invitation) => invitation.id)]}
          >
            {link ? <NewLink link={link} onDone={() => setNewLink(null)} /> : null}
            <InvitationList
              invitations={invitations}
              busy={busy}
              onRevoke={(invitation) => run(() => revokeInvitation(team.id, invitation.id))}
            />
            {!link && invitations.length === 0 ? (
              <SettingsRow as="li" description={t('teams.invitations.empty')} />
            ) : null}
          </SettingsGroup>
          {linkLost ? (
            <ErrorText role="alert" className="mt-2 text-[13px] leading-5">
              {t('teams.invitations.lost')}
            </ErrorText>
          ) : null}
        </SettingsSection>
      ) : null}

      <SettingsSection>
        <SettingsGroup>
          {manager ? (
            <RenameTeam
              team={team}
              busy={busy}
              onRename={(name) => run(() => renameTeam(team, name), { teamChanged: true })}
            />
          ) : null}
          <LeaveTeam
            team={team}
            busy={busy}
            asked={confirming?.kind === 'leave' || confirming?.kind === 'delete'}
            onAsk={() => setConfirming({ kind: owner ? 'delete' : 'leave' })}
            onCancel={() => setConfirming(null)}
            onConfirm={() =>
              run(() => (owner ? deleteTeam(team) : leaveTeam(team.id)), { ownRoleChanged: true })
            }
          />
        </SettingsGroup>
      </SettingsSection>
    </div>
  );
}

/**
 * The owner deletes the team, anyone else leaves it. Once asked, the question takes the row's
 * place.
 */
function LeaveTeam({
  team,
  busy,
  asked,
  onAsk,
  onCancel,
  onConfirm,
}: {
  team: Team;
  busy: boolean;
  asked: boolean;
  onAsk: () => void;
  onCancel: () => void;
  onConfirm: () => void;
}) {
  const t = useT();
  const kind = team.role === 'owner' ? 'delete' : 'leave';
  if (asked) {
    return (
      <div className="bg-surface px-4 pb-4 pt-3.5">
        <ConfirmInline
          title={t(`teams.${kind}.confirm`, { team: team.name })}
          cancelLabel={t('teams.cancel')}
          confirmLabel={t(`teams.${kind}.action`)}
          busy={busy}
          onCancel={onCancel}
          onConfirm={onConfirm}
        >
          {t(`teams.${kind}.help`)}
        </ConfirmInline>
      </div>
    );
  }
  return (
    <SettingsRow
      title={t(`teams.${kind}.action`)}
      about={kind === 'delete' ? t('teams.leave.ownerHelp') : undefined}
    >
      <button
        type="button"
        aria-label={t(`teams.${kind}.action`)}
        className={DANGER}
        disabled={busy}
        onClick={onAsk}
      >
        {t(`teams.${kind}.short`)}
      </button>
    </SettingsRow>
  );
}

const MEMBER_ACTIONS = {
  transfer: {
    title: 'teams.members.confirmTransfer',
    help: 'teams.members.confirmTransferHelp',
    label: 'teams.members.makeOwner',
  },
  remove: {
    title: 'teams.members.confirmRemove',
    help: 'teams.members.confirmRemoveHelp',
    label: 'teams.members.remove',
  },
  promote: {
    title: 'teams.members.confirmAdmin',
    help: 'teams.members.adminHelp',
    label: 'teams.members.makeAdmin',
  },
  demote: {
    title: 'teams.members.confirmRevokeAdmin',
    help: 'teams.members.revokeAdminHelp',
    label: 'teams.members.revokeAdmin',
  },
} as const;

function nameOf(person: TeamPerson): string {
  return person.display_name || person.email || person.user_id;
}

function Person({ person }: { person: TeamPerson & { you?: boolean } }) {
  const t = useT();
  return (
    <span className="flex min-w-0 items-center gap-3">
      {/* eslint-disable-next-line @next/next/no-img-element -- a server-generated data URL */}
      <img
        src={person.avatar_data_url}
        alt=""
        className="h-8 w-8 shrink-0 rounded-full bg-surface-muted"
      />
      <span className="min-w-0">
        <span className="flex flex-wrap items-center gap-x-2 gap-y-1">
          <span className="min-w-0 break-words">{nameOf(person)}</span>
          {person.you ? <Badge>{t('teams.members.you')}</Badge> : null}
        </span>
        {person.display_name && person.email && person.email !== person.display_name ? (
          <span className="block break-words text-[13px] font-normal leading-5 text-secondary">
            {person.email}
          </span>
        ) : null}
      </span>
    </span>
  );
}

function RenameTeam({
  team,
  busy,
  onRename,
}: {
  team: Team;
  busy: boolean;
  onRename: (name: string) => Promise<boolean>;
}) {
  const t = useT();
  const labelId = useId();
  const [name, setName] = useState(team.name);
  useEffect(() => setName(team.name), [team.name]);
  const trimmed = name.trim();
  return (
    <form
      onSubmit={(event) => {
        event.preventDefault();
        if (trimmed && trimmed !== team.name) void onRename(trimmed);
      }}
    >
      <SettingsRow title={t('teams.rename.label')} titleId={labelId}>
        <input
          aria-labelledby={labelId}
          className={`${INPUT} w-56 max-w-full`}
          value={name}
          maxLength={80}
          disabled={busy}
          onChange={(event) => setName(event.target.value)}
        />
        <button
          type="submit"
          className={`${SECONDARY} ui-button-held`}
          disabled={!trimmed || trimmed === team.name}
          aria-disabled={busy}
        >
          {t('teams.rename.save')}
        </button>
      </SettingsRow>
    </form>
  );
}

function NewLink({ link, onDone }: { link: string; onDone: () => void }) {
  const t = useT();
  const labelId = useId();
  const helpId = useId();
  const [failed, setFailed] = useState(false);
  return (
    <SettingsRow
      as="li"
      title={t('teams.invitations.linkLabel')}
      titleId={labelId}
      description={t('teams.invitations.linkHelp')}
      descriptionId={helpId}
      details={
        <>
          <input
            readOnly
            aria-labelledby={labelId}
            aria-describedby={helpId}
            className={`${INPUT} w-full font-mono text-[13px]`}
            value={link}
            onFocus={(event) => event.target.select()}
          />
          {failed ? (
            <ErrorText role="alert" className="mt-1 text-xs">
              {t('teams.invitations.copyFailed')}
            </ErrorText>
          ) : null}
        </>
      }
    >
      <CopyButton
        text={link}
        label={t('teams.invitations.copy')}
        copiedLabel={t('teams.invitations.copied')}
        onCopy={(copied) => setFailed(!copied)}
      />
      <button type="button" className={`${GHOST} ui-ghost-end`} onClick={onDone}>
        {t('teams.invitations.done')}
      </button>
    </SettingsRow>
  );
}

const INVITATION_TONE: Partial<Record<string, StatusTone>> = {
  pending: 'warning',
  approved: 'success',
};

function InvitationList({
  invitations,
  busy,
  onRevoke,
}: {
  invitations: TeamInvitation[];
  busy: boolean;
  onRevoke: (invitation: TeamInvitation) => void;
}) {
  const t = useT();
  const { locale } = useLocale();
  return invitations.map((invitation) => {
    const status =
      invitation.status === 'claimed' && invitation.request_state
        ? invitation.request_state
        : invitation.status;
    const revocable =
      invitation.status === 'open' ||
      (invitation.status === 'claimed' && invitation.request_state === 'pending');
    const expires = formatTeamTime(locale, invitation.expires_at);
    const expiry =
      invitation.status === 'open' ? t('teams.invitations.expires', { expires }) : null;
    return (
      <SettingsRow
        as="li"
        key={invitation.id}
        plain
        title={t('teams.invitations.created', {
          created: formatTeamTime(locale, invitation.created_at),
        })}
        description={expiry}
      >
        <StatusText tone={INVITATION_TONE[status] ?? 'neutral'}>
          {t(`teams.invitations.status.${status}`)}
        </StatusText>
        {revocable ? (
          <button
            type="button"
            className={`${GHOST} ui-ghost-end ui-button-held`}
            aria-disabled={busy}
            onClick={() => onRevoke(invitation)}
          >
            {t('teams.invitations.revoke')}
          </button>
        ) : null}
      </SettingsRow>
    );
  });
}
