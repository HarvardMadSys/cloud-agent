'use client';

import { DisclosureChevron } from '@/components/ui/DisclosureChevron';
import { Disclosing, DisclosingSlot } from '@/components/ui/Disclosing';
import { ErrorText } from '@/components/ui/ErrorText';
import { MovingRows } from '@/components/ui/MovingRows';
import { useCallback, useEffect, useId, useRef, useState } from 'react';
import { useAuth, useLocale, useT } from '@/components/providers';
import {
  SettingsGroup,
  SettingsLoading,
  SettingsRow,
  SettingsSection,
} from '@/components/features/settings/layout';
import { Badge } from '@/components/ui/Badge';
import { StatusText } from '@/components/ui/StatusText';
import { SettingsPage } from '@/components/features/settings/SettingsPage';
import { ownTeams } from '@/components/features/settings/settingsReads';
import { createTeam, newRequestKey, type OwnJoinRequest, type Team } from '@/lib/api/teams';
import { RetryNotice } from '@/components/ui/RetryNotice';
import { TeamDetails } from './TeamDetails';
import { GHOST, INPUT, SECONDARY, formatTeamTime, teamErrorMessage } from './teamUi';
import '@/lib/i18n/dictionaries/teams';

export function TeamsSettingsView() {
  const t = useT();
  const { state } = useAuth();
  if (state.user?.id) return <Teams key={state.user.id} account={state.user.id} />;
  return (
    <SettingsPage title={t('teams.title')} description={t('teams.description')}>
      <p className="mt-6 text-sm text-secondary">{t('teams.signIn')}</p>
    </SettingsPage>
  );
}

/** The one team there is opens by itself. */
const onlyOne = (teams: Team[]) => (teams.length === 1 ? teams[0].id : null);

function Teams({ account }: { account: string }) {
  const t = useT();
  const { locale } = useLocale();
  const [kept] = useState(() => ownTeams.last(account));
  const [teams, setTeams] = useState<Team[] | null>(kept?.teams ?? null);
  const [requests, setRequests] = useState<OwnJoinRequest[]>(kept?.requests ?? []);
  const [failed, setFailed] = useState(false);
  const [reload, setReload] = useState(0);
  const [openTeamId, setOpenTeamId] = useState(() => onlyOne(kept?.teams ?? []));
  const [creating, setCreating] = useState(false);
  const createButton = useRef<HTMLButtonElement>(null);
  const createFormId = useId();
  const retry = useCallback(() => setReload((value) => value + 1), []);
  /** Something has changed since the teams on screen were read. */
  const outdated = useRef(false);
  const refresh = useCallback(() => {
    outdated.current = true;
    retry();
  }, [retry]);

  useEffect(() => {
    let current = true;
    const opening = reload === 0;
    setFailed(false);
    void (opening ? ownTeams.read(account) : ownTeams.reread(account))
      .then((answer) => {
        if (!current) return;
        outdated.current = false;
        setTeams(answer.teams);
        setRequests(answer.requests);
        // One closed since the page opened with it stays closed.
        const only = onlyOne(answer.teams);
        const closed = opening && kept !== null && only === onlyOne(kept.teams);
        setOpenTeamId((open) =>
          answer.teams.some((team) => team.id === open) ? open : closed ? null : only,
        );
      })
      .catch(() => {
        if (!current) return;
        setFailed(true);
        if (outdated.current) setTeams(null);
      });
    return () => {
      current = false;
    };
  }, [account, kept, reload]);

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
        <RetryNotice className="mt-10 text-sm" message={t('teams.loadFailed')} onRetry={retry} />
      ) : null}
      {teams === null ? (
        failed ? null : (
          <SettingsSection>
            <SettingsLoading>{t('teams.loading')}</SettingsLoading>
          </SettingsSection>
        )
      ) : teams.length === 0 ? (
        <SettingsSection>
          <SettingsGroup>
            <SettingsRow description={t('teams.empty')} />
          </SettingsGroup>
        </SettingsSection>
      ) : (
        <MovingRows
          as="ul"
          rows={teams.map((team) => team.id)}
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
                  <Badge>{t(`teams.role.${team.role}`)}</Badge>
                  <StatusText dot={false} className="text-[13px] leading-5">
                    {t(team.member_count === 1 ? 'teams.memberCountOne' : 'teams.memberCount', {
                      count: team.member_count,
                    })}
                  </StatusText>
                  <span className="ml-auto flex h-6 items-center">
                    <DisclosureChevron open={open} className="text-muted" />
                  </span>
                </button>
                {open ? (
                  <div id={`team-${team.id}`} data-disclosure-body="" className="pb-10">
                    <TeamDetails account={account} team={team} onChanged={refresh} />
                  </div>
                ) : null}
              </Disclosing>
            );
          })}
        </MovingRows>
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
  useEffect(() => input.current?.focus(), []);
  // A retry after a lost response finds the first create instead of making a second team. Another
  // name is another team, so it takes another key.
  const intent = useRef<{ name: string; key: string } | null>(null);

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
        if (intent.current?.name !== trimmed) {
          intent.current = { name: trimmed, key: newRequestKey() };
        }
        try {
          const team = await createTeam(trimmed, intent.current.key);
          intent.current = null;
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
