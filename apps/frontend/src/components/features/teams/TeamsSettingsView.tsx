'use client';

import { DisclosureChevron } from '@/components/ui/DisclosureChevron';
import { Disclosing, DisclosingSlot } from '@/components/ui/Disclosing';
import { ErrorText } from '@/components/ui/ErrorText';
import { MovingRows } from '@/components/ui/MovingRows';
import { useEffect, useId, useRef, useState } from 'react';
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
import { createTeam, newRequestKey, type Team } from '@/lib/api/teams';
import { useAction } from '@/lib/useAction';
import { useRefocus } from '@/lib/useRefocus';
import { RetryNotice } from '@/components/ui/RetryNotice';
import { TeamDetails } from './TeamDetails';
import { GHOST, INPUT, SECONDARY, formatTeamTime, teamErrorMessage } from './teamUi';
import { useTeamRead } from './useTeamRead';
import '@/lib/i18n/dictionaries/teams';

export function TeamsSettingsView() {
  const t = useT();
  const { state } = useAuth();
  if (state.user?.id) return <Teams key={state.user.id} />;
  return (
    <SettingsPage title={t('teams.title')}>
      <p className="mt-6 text-sm text-secondary">{t('teams.signIn')}</p>
    </SettingsPage>
  );
}

/** The one team there is opens by itself. */
const onlyOne = (teams: Team[]) => (teams.length === 1 ? teams[0].id : null);
const listed = (teams: Team[], id: string | null) => teams.find((team) => team.id === id)?.id;

function Teams() {
  const t = useT();
  const { locale } = useLocale();
  const { data, error, outdated, refreshing, refresh, changed } = useTeamRead(ownTeams, []);
  const teams = outdated ? null : (data?.teams ?? null);
  const requests = data?.requests ?? [];
  const [openTeamId, setOpenTeamId] = useState(() => onlyOne(teams ?? []));
  const [shown, setShown] = useState(data);
  if (data !== null && data !== shown) {
    setShown(data);
    // One closed since the page opened with it stays closed.
    const only = onlyOne(data.teams);
    const closed = shown !== null && only === onlyOne(shown.teams);
    setOpenTeamId((open) => listed(data.teams, open) ?? (closed ? null : only));
  }
  const [creating, setCreating] = useState(false);
  const createButton = useRef<HTMLButtonElement>(null);
  const createFormId = useId();
  const page = useRef<HTMLDivElement>(null);
  const heading = useRef<HTMLHeadingElement>(null);
  // Retry holds focus while it reads, and goes once it has.
  const refocus = useRefocus(page, heading);

  /** The one team there is opens by itself again, also where the answer is the same. */
  const opened = (answer: typeof data) => {
    if (answer) setOpenTeamId((open) => listed(answer.teams, open) ?? onlyOne(answer.teams));
    return answer;
  };
  const reread = async () => void opened(await changed());
  const retry = async () => {
    if (opened(await refresh())) refocus([]);
  };

  const pending = requests.filter((request) => request.state === 'pending');

  return (
    <SettingsPage
      title={t('teams.title')}
      headingRef={heading}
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
      <div ref={page}>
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
                void reread();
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

        {error !== null ? (
          <RetryNotice
            className="mt-10 text-sm"
            message={t('teams.loadFailed')}
            busy={refreshing}
            onRetry={() => void retry()}
          />
        ) : null}
        {teams === null ? (
          error !== null ? null : (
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
                    data-focus={`team:${team.id}`}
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
                      <TeamDetails
                        team={team}
                        onChanged={() => void reread()}
                        onRetried={() => refocus(`team:${team.id}`)}
                      />
                    </div>
                  ) : null}
                </Disclosing>
              );
            })}
          </MovingRows>
        )}
      </div>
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
  const { busy: saving, error, run, clear } = useAction((cause) => teamErrorMessage(t, cause));
  const labelId = useId();
  const input = useRef<HTMLInputElement>(null);
  useEffect(() => input.current?.focus(), []);
  // A retry after a lost response finds the first create instead of making a second team. Another
  // name is another team, so it takes another key.
  const intent = useRef<{ name: string; key: string } | null>(null);
  async function create(trimmed: string) {
    if (intent.current?.name !== trimmed) {
      intent.current = { name: trimmed, key: newRequestKey() };
    }
    const team = await createTeam(trimmed, intent.current.key);
    intent.current = null;
    setName('');
    onCreated(team);
  }

  return (
    <form
      id={id}
      className="mt-5"
      aria-busy={saving}
      onSubmit={(event) => {
        event.preventDefault();
        const trimmed = name.trim();
        if (trimmed) void run(() => create(trimmed));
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
              clear();
            }}
            disabled={saving}
          />
          <button type="button" className={GHOST} disabled={saving} onClick={onCancel}>
            {t('teams.cancel')}
          </button>
          <button
            type="submit"
            className={`${SECONDARY} ui-button-held`}
            disabled={!name.trim()}
            aria-disabled={saving}
          >
            {saving ? t('teams.create.saving') : t('teams.create.submit')}
          </button>
        </SettingsRow>
      </SettingsGroup>
    </form>
  );
}
