'use client';

import { Disclosing, DisclosingSlot } from '@/components/ui/Disclosing';
import { ErrorText } from '@/components/ui/ErrorText';
import { useCallback, useEffect, useId, useRef, useState } from 'react';
import { useAuth, useLocale, useT } from '@/components/providers';
import {
  DisclosureChevron,
  SettingsBadge,
  SettingsGroup,
  SettingsRow,
  SettingsSection,
  StatusText,
} from '@/components/features/settings/layout';
import { SettingsPage } from '@/components/features/settings/SettingsPage';
import {
  createTeam,
  listOwnJoinRequests,
  listTeams,
  newRequestKey,
  type OwnJoinRequest,
  type Team,
} from '@/lib/api/teams';
import { TeamDetails } from './TeamDetails';
import { GHOST, INPUT, SECONDARY, formatTeamTime, teamErrorMessage } from './teamUi';

export function TeamsSettingsView() {
  const t = useT();
  const { state } = useAuth();
  if (state.user?.id) return <Teams key={state.user.id} />;
  return (
    <SettingsPage title={t('teams.title')} description={t('teams.description')}>
      <p className="mt-6 text-sm text-secondary">{t('teams.signIn')}</p>
    </SettingsPage>
  );
}

function Teams() {
  const t = useT();
  const { locale } = useLocale();
  const [teams, setTeams] = useState<Team[] | null>(null);
  const [requests, setRequests] = useState<OwnJoinRequest[]>([]);
  const [failed, setFailed] = useState(false);
  const [reload, setReload] = useState(0);
  const [openTeamId, setOpenTeamId] = useState<string | null>(null);
  const [creating, setCreating] = useState(false);
  const createButton = useRef<HTMLButtonElement>(null);
  const createFormId = useId();
  const refresh = useCallback(() => setReload((value) => value + 1), []);

  useEffect(() => {
    const controller = new AbortController();
    setFailed(false);
    void Promise.all([listTeams(controller.signal), listOwnJoinRequests(controller.signal)])
      .then(([nextTeams, nextRequests]) => {
        if (controller.signal.aborted) return;
        setTeams(nextTeams);
        setRequests(nextRequests);
        setOpenTeamId((current) =>
          current && nextTeams.some((team) => team.id === current)
            ? current
            : nextTeams.length === 1
              ? nextTeams[0].id
              : null,
        );
      })
      .catch(() => {
        if (!controller.signal.aborted) setFailed(true);
      });
    return () => controller.abort();
  }, [reload]);

  const pending = requests.filter((request) => request.state === 'pending');

  return (
    <SettingsPage
      title={t('teams.title')}
      description={t('teams.description')}
      action={
        <button
          ref={createButton}
          type="button"
          className="ui-button ui-button-secondary"
          aria-expanded={creating}
          aria-controls={creating ? createFormId : undefined}
          onClick={() => setCreating((value) => !value)}
        >
          {t('teams.create.label')}
        </button>
      }
    >
      <DisclosingSlot>
        {creating ? (
          <CreateTeam
            id={createFormId}
            onCancel={() => {
              setCreating(false);
              createButton.current?.focus();
            }}
            onCreated={(team) => {
              setCreating(false);
              createButton.current?.focus();
              setOpenTeamId(team.id);
              refresh();
            }}
          />
        ) : null}
      </DisclosingSlot>

      {pending.length ? (
        <SettingsSection title={t('teams.pendingTitle')}>
          <SettingsGroup as="ul">
            {pending.map((request) => (
              <SettingsRow
                as="li"
                key={request.id}
                title={request.team_name}
                description={t('teams.join.expires', {
                  expires: formatTeamTime(locale, request.expires_at),
                })}
              >
                <StatusText tone="warning">{t('teams.join.pendingBadge')}</StatusText>
              </SettingsRow>
            ))}
          </SettingsGroup>
        </SettingsSection>
      ) : null}

      {failed ? (
        <ErrorText
          as="div"
          role="alert"
          className="mt-10 flex flex-wrap items-center gap-3 text-sm"
        >
          {t('teams.loadFailed')}
          <button type="button" className={SECONDARY} onClick={refresh}>
            {t('teams.retry')}
          </button>
        </ErrorText>
      ) : teams === null ? (
        <p role="status" className="mt-10 text-[13px] leading-5 text-muted">
          {t('teams.loading')}
        </p>
      ) : teams.length === 0 ? (
        <SettingsSection>
          <SettingsGroup>
            <SettingsRow description={t('teams.empty')} />
          </SettingsGroup>
        </SettingsSection>
      ) : (
        // Teams are divided by hairlines; an open one lays its sections out
        // under its own line, each with the one bordered group it needs.
        <ul
          className="mt-10 divide-y divide-border border-y border-border"
          aria-label={t('teams.listLabel')}
        >
          {teams.map((team) => {
            const open = openTeamId === team.id;
            return (
              <Disclosing as="li" open={open} key={team.id}>
                <button
                  type="button"
                  aria-expanded={open}
                  aria-controls={`team-${team.id}`}
                  onClick={() => setOpenTeamId(open ? null : team.id)}
                  className="ui-focus-ring ui-press-wide flex min-h-14 w-full flex-wrap items-center gap-x-3 gap-y-1 rounded-md py-3 text-left"
                >
                  <span className="min-w-0 break-words text-[15px] font-semibold leading-6 text-foreground">
                    {team.name}
                  </span>
                  <SettingsBadge>{t(`teams.role.${team.role}`)}</SettingsBadge>
                  <StatusText dot={false}>
                    {t(team.member_count === 1 ? 'teams.memberCountOne' : 'teams.memberCount', {
                      count: team.member_count,
                    })}
                  </StatusText>
                  <span className="ml-auto flex h-6 items-center">
                    <DisclosureChevron open={open} />
                  </span>
                </button>
                {open ? (
                  <div id={`team-${team.id}`} data-disclosure-body="" className="pb-10">
                    <TeamDetails team={team} onChanged={refresh} />
                  </div>
                ) : null}
              </Disclosing>
            );
          })}
        </ul>
      )}
    </SettingsPage>
  );
}

function CreateTeam({
  id,
  onCreated,
  onCancel,
}: {
  id: string;
  onCreated: (team: Team) => void;
  onCancel: () => void;
}) {
  const t = useT();
  const [name, setName] = useState('');
  const [error, setError] = useState<string | null>(null);
  const [saving, setSaving] = useState(false);
  const labelId = useId();
  const input = useRef<HTMLInputElement>(null);
  // The form opens from the page's New team button: typing starts at once.
  useEffect(() => input.current?.focus(), []);
  // One key per intended team: a retry after a lost response finds the first
  // create instead of making a second team.
  const requestKey = useRef(newRequestKey());

  return (
    <form
      id={id}
      className="mt-5"
      aria-busy={saving}
      onSubmit={async (event) => {
        event.preventDefault();
        const trimmed = name.trim();
        if (!trimmed || saving) return;
        setSaving(true);
        setError(null);
        try {
          const team = await createTeam(trimmed, requestKey.current);
          requestKey.current = newRequestKey();
          setName('');
          onCreated(team);
        } catch (cause) {
          setError(teamErrorMessage(t, cause));
        } finally {
          setSaving(false);
        }
      }}
    >
      <SettingsGroup>
        <SettingsRow
          title={t('teams.create.placeholder')}
          titleId={labelId}
          details={
            error ? (
              <ErrorText role="alert" className="text-[13px] leading-5">
                {error}
              </ErrorText>
            ) : null
          }
        >
          <input
            ref={input}
            aria-labelledby={labelId}
            className={`${INPUT} w-56 max-w-full`}
            value={name}
            maxLength={80}
            onChange={(event) => {
              setName(event.target.value);
              setError(null);
            }}
            disabled={saving}
          />
          <button type="button" className={GHOST} disabled={saving} onClick={onCancel}>
            {t('teams.cancel')}
          </button>
          <button type="submit" className={SECONDARY} disabled={saving || !name.trim()}>
            {saving ? t('teams.create.saving') : t('teams.create.submit')}
          </button>
        </SettingsRow>
      </SettingsGroup>
    </form>
  );
}
