'use client';

import { useCopy } from '@/components/ui/CopyFeedback';
import { CrossfadeLabel } from '@/components/ui/CrossfadeLabel';
import { ErrorText } from '@/components/ui/ErrorText';
import { announce } from '@/lib/announce';
import { useCallback, useEffect, useId, useRef, useState } from 'react';
import { useLocale, useT } from '@/components/providers';
import {
  SettingsBadge,
  SettingsGroup,
  SettingsRow,
  SettingsSection,
  StatusText,
  type StatusTone,
} from '@/components/features/settings/layout';
import {
  MENU_ACTIONS,
  MENU_POSITIONED,
  MENU_ROW,
  MENU_ROW_DESTRUCTIVE,
} from '@/components/ui/menuStyles';
import { usePopupMenu } from '@/components/ui/usePopupMenu';
import {
  createInvitation,
  decideJoinRequest,
  deleteTeam,
  invitationLink,
  leaveTeam,
  listInvitations,
  listJoinRequests,
  listMembers,
  newRequestKey,
  removeMember,
  renameTeam,
  revokeInvitation,
  setTeamMemberRole,
  transferOwnership,
  type Team,
  type TeamInvitation,
  type TeamJoinRequest,
  type TeamMember,
  type TeamPerson,
} from '@/lib/api/teams';
import { APIError } from '@/lib/utils/errors';
import {
  DANGER,
  DETAILS,
  GHOST,
  INPUT,
  SECONDARY,
  formatTeamTime,
  teamErrorMessage,
} from './teamUi';

type MemberAction = 'remove' | 'transfer' | 'promote' | 'demote';

type Confirming = { kind: MemberAction; userId: string } | { kind: 'leave' | 'delete' } | null;

export function TeamDetails({ team, onChanged }: { team: Team; onChanged: () => void }) {
  const t = useT();
  const owner = team.role === 'owner';
  const manager = owner || team.role === 'admin';
  const [members, setMembers] = useState<TeamMember[] | null>(null);
  const [requests, setRequests] = useState<TeamJoinRequest[]>([]);
  const [invitations, setInvitations] = useState<TeamInvitation[]>([]);
  const [loadFailed, setLoadFailed] = useState(false);
  const [reload, setReload] = useState(0);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [confirming, setConfirming] = useState<Confirming>(null);
  const [link, setLink] = useState<string | null>(null);
  const [linkLost, setLinkLost] = useState(false);
  const inviteKey = useRef(newRequestKey());

  useEffect(() => {
    const controller = new AbortController();
    setLoadFailed(false);
    void Promise.all([
      listMembers(team.id, controller.signal),
      manager ? listJoinRequests(team.id, controller.signal) : Promise.resolve([]),
      manager ? listInvitations(team.id, controller.signal) : Promise.resolve([]),
    ])
      .then(([nextMembers, nextRequests, nextInvitations]) => {
        if (controller.signal.aborted) return;
        setMembers(nextMembers);
        setRequests(nextRequests);
        setInvitations(nextInvitations);
      })
      .catch((cause) => {
        if (controller.signal.aborted) return;
        setLoadFailed(true);
        // The role or membership this team was opened with is out of date:
        // re-read the list, since a retry here would ask again as that role.
        if (
          cause instanceof APIError &&
          (cause.code === 'forbidden' || cause.code === 'not_found')
        ) {
          onChanged();
        }
      });
    return () => controller.abort();
  }, [team.id, manager, reload, onChanged]);

  /**
   * Run one change, then re-read this team and, when asked, the team list.
   *
   * A change that ends the role this view reads the team with (leaving,
   * deleting, handing it over) re-reads only the list: asked again as that
   * role, the team would answer 404 or 403, and the view would show an error
   * until the list dropped it or opened it with the new role.
   */
  const run = useCallback(
    async (
      action: () => Promise<unknown>,
      { teamChanged = false, ownRoleChanged = false } = {},
    ) => {
      if (busy) return false;
      setBusy(true);
      setError(null);
      try {
        await action();
        setConfirming(null);
        if (!ownRoleChanged) setReload((value) => value + 1);
        if (teamChanged || ownRoleChanged) onChanged();
        return true;
      } catch (cause) {
        setError(teamErrorMessage(t, cause));
        // A refusal can mean the page is stale; show what is true now.
        setReload((value) => value + 1);
        onChanged();
        setConfirming(null);
        return false;
      } finally {
        setBusy(false);
      }
    },
    [busy, onChanged, t],
  );

  if (loadFailed) {
    return (
      <ErrorText as="div" role="alert" className="flex flex-wrap items-center gap-3 text-sm">
        {t('teams.loadFailed')}
        <button type="button" className={SECONDARY} onClick={() => setReload((v) => v + 1)}>
          {t('teams.retry')}
        </button>
      </ErrorText>
    );
  }
  if (members === null) {
    return (
      <p role="status" className="text-[13px] leading-5 text-muted">
        {t('teams.loading')}
      </p>
    );
  }

  return (
    <div aria-busy={busy}>
      {error ? (
        <ErrorText role="alert" className="text-[13px] leading-5">
          {error}
        </ErrorText>
      ) : null}

      <SettingsSection title={t('teams.members.title')} className={error ? '!mt-4' : '!mt-0'}>
        <SettingsGroup as="ul">
          {members.map((member) => {
            const name = nameOf(member);
            // The owner changes roles and hands the team over; an admin only
            // removes ordinary members.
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
                    <Confirm
                      title={t(MEMBER_ACTIONS[asked.kind].title, { name })}
                      description={t(MEMBER_ACTIONS[asked.kind].help)}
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
                    />
                  ) : null
                }
              >
                <StatusText dot={false}>{t(`teams.role.${member.role}`)}</StatusText>
                {removable ? (
                  <button
                    type="button"
                    className={GHOST}
                    disabled={busy}
                    onClick={() => setConfirming({ kind: 'remove', userId: member.user_id })}
                  >
                    {t('teams.members.remove')}
                  </button>
                ) : null}
                {actions.length ? (
                  <MemberMenu
                    label={t('teams.members.more', { name })}
                    actions={actions}
                    disabled={busy}
                    onAction={(kind) => setConfirming({ kind, userId: member.user_id })}
                  />
                ) : null}
              </SettingsRow>
            );
          })}
        </SettingsGroup>
      </SettingsSection>

      {manager ? (
        <SettingsSection title={t('teams.requests.title')}>
          <SettingsGroup as="ul">
            {requests.length === 0 ? (
              <SettingsRow as="li" description={t('teams.requests.empty')} />
            ) : (
              requests.map((request) => (
                <SettingsRow as="li" key={request.id} title={<Person person={request} />}>
                  <button
                    type="button"
                    className={GHOST}
                    disabled={busy}
                    onClick={() => run(() => decideJoinRequest(team.id, request.id, false))}
                  >
                    {t('teams.requests.decline')}
                  </button>
                  <button
                    type="button"
                    className={SECONDARY}
                    disabled={busy}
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
          description={t('teams.invitations.help')}
          action={
            <button
              type="button"
              className={GHOST}
              disabled={busy}
              onClick={() =>
                run(async () => {
                  setLink(null);
                  setLinkLost(false);
                  const created = await createInvitation(team.id, inviteKey.current);
                  inviteKey.current = newRequestKey();
                  if (created.token) setLink(invitationLink(created.token));
                  else setLinkLost(true);
                })
              }
            >
              {t('teams.invitations.create')}
            </button>
          }
        >
          <SettingsGroup as="ul">
            {link ? <NewLink link={link} onDone={() => setLink(null)} /> : null}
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
 * The way out of a team: its owner deletes it, anyone else leaves it. The
 * question takes the row's place once asked.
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
        <Confirm
          bare
          title={t(`teams.${kind}.confirm`, { team: team.name })}
          description={t(`teams.${kind}.help`)}
          confirmLabel={t(`teams.${kind}.action`)}
          busy={busy}
          onCancel={onCancel}
          onConfirm={onConfirm}
        />
      </div>
    );
  }
  return (
    <SettingsRow description={t(kind === 'delete' ? 'teams.leave.ownerHelp' : 'teams.leave.help')}>
      <button type="button" className={DANGER} disabled={busy} onClick={onAsk}>
        {t(`teams.${kind}.action`)}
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

/**
 * A member or applicant as a row's title: the picture, then the name over the
 * email. The row's own `description` would start under the picture.
 */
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
          {person.you ? <SettingsBadge>{t('teams.members.you')}</SettingsBadge> : null}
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

/** What the owner can do with a member, behind one button per row. */
function MemberMenu({
  label,
  actions,
  disabled,
  onAction,
}: {
  label: string;
  actions: { action: MemberAction; label: string }[];
  disabled: boolean;
  onAction: (action: MemberAction) => void;
}) {
  const [open, setOpen] = useState(false);
  const trigger = useRef<HTMLButtonElement>(null);
  const menu = useRef<HTMLDivElement>(null);
  const id = useId();
  const popup = usePopupMenu({
    open,
    onOpenChange: setOpen,
    triggerRef: trigger,
    menuRef: menu,
    placement: { gap: 4, width: 192, maxWidth: 240, preferredHeight: 128, maxHeight: 320 },
  });
  return (
    <div className="relative">
      <button
        ref={trigger}
        type="button"
        aria-label={label}
        title={label}
        aria-haspopup="menu"
        aria-expanded={open}
        aria-controls={open ? id : undefined}
        disabled={disabled}
        onClick={() => setOpen(!open)}
        onKeyDown={popup.triggerKeyDown}
        className="ui-icon-button ui-button-ghost [@media(pointer:coarse)]:min-h-11 [@media(pointer:coarse)]:min-w-11"
      >
        <svg aria-hidden="true" width="16" height="16" viewBox="0 0 24 24" fill="currentColor">
          <circle cx="5" cy="12" r="1.75" />
          <circle cx="12" cy="12" r="1.75" />
          <circle cx="19" cy="12" r="1.75" />
        </svg>
      </button>
      {open ? (
        <div
          id={id}
          ref={menu}
          role="menu"
          aria-label={label}
          style={popup.style}
          className={`${MENU_ACTIONS} ${MENU_POSITIONED} w-48`}
          onKeyDown={popup.onKeyDown}
        >
          {actions.map(({ action, label: text }) => (
            <button
              key={action}
              type="button"
              role="menuitem"
              tabIndex={-1}
              onClick={() => {
                setOpen(false);
                trigger.current?.focus();
                onAction(action);
              }}
              className={action === 'remove' ? MENU_ROW_DESTRUCTIVE : MENU_ROW}
            >
              {text}
            </button>
          ))}
        </div>
      ) : null}
    </div>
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
          className={SECONDARY}
          disabled={busy || !trimmed || trimmed === team.name}
        >
          {t('teams.rename.save')}
        </button>
      </SettingsRow>
    </form>
  );
}

/** A link just made: shown once, as the first row of the links. */
function NewLink({ link, onDone }: { link: string; onDone: () => void }) {
  const t = useT();
  const labelId = useId();
  const helpId = useId();
  const { state, copy } = useCopy();
  return (
    <SettingsRow
      as="li"
      title={t('teams.invitations.linkLabel')}
      titleId={labelId}
      description={t('teams.invitations.linkHelp')}
      descriptionId={helpId}
      details={
        <input
          readOnly
          aria-labelledby={labelId}
          aria-describedby={helpId}
          className={`${INPUT} w-full font-mono text-[13px]`}
          value={link}
          onFocus={(event) => event.target.select()}
        />
      }
    >
      <button
        type="button"
        className={SECONDARY}
        onClick={async () => {
          if (await copy(link)) announce(t('teams.invitations.copied'));
        }}
      >
        <CrossfadeLabel id={state === 'copied' ? 'copied' : 'copy'}>
          {state === 'copied' ? t('teams.invitations.copied') : t('teams.invitations.copy')}
        </CrossfadeLabel>
      </button>
      <button type="button" className={GHOST} onClick={onDone}>
        {t('teams.invitations.done')}
      </button>
    </SettingsRow>
  );
}

/** How a link's state reads: one waiting on the reader stands out, a used one is settled. */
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
            className={GHOST}
            disabled={busy}
            onClick={() => onRevoke(invitation)}
          >
            {t('teams.invitations.revoke')}
          </button>
        ) : null}
      </SettingsRow>
    );
  });
}

/**
 * A question asked in place, under the row it is about. `bare` is for one that
 * stands as a row of its own, with no row above to be set off from.
 */
function Confirm({
  title,
  description,
  confirmLabel,
  busy,
  bare = false,
  onConfirm,
  onCancel,
}: {
  title: string;
  description: string;
  confirmLabel: string;
  busy: boolean;
  bare?: boolean;
  onConfirm: () => void;
  onCancel: () => void;
}) {
  const t = useT();
  return (
    <div role="group" aria-label={title} className={bare ? '' : DETAILS}>
      <p className="text-sm font-medium leading-5 text-foreground">{title}</p>
      <p className="mt-0.5 max-w-lg text-pretty text-[13px] leading-5 text-secondary">
        {description}
      </p>
      <div className="mt-3 flex flex-wrap gap-2">
        <button type="button" className={DANGER} disabled={busy} onClick={onConfirm}>
          {confirmLabel}
        </button>
        <button type="button" className={GHOST} disabled={busy} onClick={onCancel}>
          {t('teams.cancel')}
        </button>
      </div>
    </div>
  );
}
