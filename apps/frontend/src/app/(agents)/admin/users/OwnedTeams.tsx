'use client';
// The teams a closed account still owns. A team belongs to its members too,
// so erasing the owner never deletes one that others use: an administrator
// hands it to one of them first, as the owner's own ownership transfer would.
// A team the account owns alone is deleted when it is erased.
import { useState } from 'react';
import { FormField } from '@/components/ui/FormField';
import { Select } from '@/components/ui/Select';
import { useT } from '@/components/providers/LocaleProvider';
import { transferOwnedTeam, type OwnedTeam } from '@/lib/api/accountAdmin';
import { getErrorMessage } from '@/lib/utils/errors';
import { ReadNotice } from '../ReadNotice';
import { useAdminView } from '../adminKept';
import { accountTeams } from '../reads/users';
import { HeadingAbout, Notice } from '../console';
import { useAdminRead } from '../useAdminRead';

function TeamRow({
  accountId,
  team,
  onChanged,
}: {
  accountId: string;
  team: OwnedTeam;
  onChanged: (teams: OwnedTeam[]) => void;
}) {
  const t = useT();
  // No member is chosen for the administrator: a team goes to the one they pick.
  const [member, setMember] = useState('');
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  // A member with no sign-in label is Unnamed user, with the id that tells
  // two of them apart.
  const nameOf = (m: OwnedTeam['members'][number]) =>
    m.label ?? t('adminAccounts.unnamedWithId', { id: m.user_id });
  const options = team.members.map((m) => ({
    value: m.user_id,
    label:
      m.role === 'admin' ? t('adminAccounts.teams.teamAdmin', { label: nameOf(m) }) : nameOf(m),
  }));
  const chosen = team.members.find((m) => m.user_id === member);
  async function handOver() {
    setBusy(true);
    setError(null);
    try {
      onChanged((await transferOwnedTeam(accountId, team.id, member)).teams);
    } catch (cause) {
      setError(getErrorMessage(cause));
    } finally {
      setBusy(false);
    }
  }
  return (
    <li className="space-y-2 border-b border-border/60 py-3 last:border-b-0">
      <p className="text-sm font-medium break-all text-foreground">
        {team.name} <span className="font-mono text-xs text-muted">{team.id}</span>
      </p>
      {team.members.length === 0 && team.ineligible_members === 0 && (
        <p className="text-xs text-secondary">{t('adminAccounts.teams.alone')}</p>
      )}
      {team.members.length > 0 && (
        <div className="flex flex-wrap items-center gap-2">
          <FormField layout="inline" label={t('adminAccounts.teams.newOwner')}>
            <Select
              value={member}
              disabled={busy}
              onValueChange={setMember}
              placeholder={t('adminAccounts.teams.chooseOwner')}
              options={options}
            />
          </FormField>
          <button
            type="button"
            className="ui-button ui-button-secondary"
            disabled={busy || !chosen}
            onClick={() => void handOver()}
          >
            {chosen
              ? t('adminAccounts.teams.handOverTo', { team: team.name, label: nameOf(chosen) })
              : t('adminAccounts.teams.handOver')}
          </button>
        </div>
      )}
      {team.ineligible_members > 0 && (
        <p className="text-xs text-secondary">
          {team.ineligible_members === 1
            ? t('adminAccounts.teams.ineligibleOne')
            : t('adminAccounts.teams.ineligible', { count: team.ineligible_members })}
        </p>
      )}
      {error && <Notice error>{error}</Notice>}
    </li>
  );
}

/** The reads of the page this is on say so. */
const ignoreDenied = () => {};

export function OwnedTeams({
  accountId,
  reload,
  onHandedOver,
}: {
  accountId: string;
  reload: number;
  /** After a team was handed over, so what erasure waits for is counted again. */
  onHandedOver?: () => void;
}) {
  const t = useT();
  const { data, error, retry, replace } = useAdminRead(
    useAdminView(accountTeams, accountId),
    reload,
    ignoreDenied,
  );
  const teams = data?.teams;
  if (error) return <ReadNotice translated error={error} onRetry={retry} />;
  if (!teams || teams.length === 0) return null;
  return (
    <div>
      <HeadingAbout name={t('adminAccounts.teams.title')} about={t('adminAccounts.teams.about')}>
        <p className="text-sm font-medium text-foreground">{t('adminAccounts.teams.title')}</p>
      </HeadingAbout>
      <p className="text-xs leading-5 text-secondary">{t('adminAccounts.teams.explain')}</p>
      <ul className="mt-1 border-t border-border/60">
        {teams.map((team) => (
          <TeamRow
            key={team.id}
            accountId={accountId}
            team={team}
            onChanged={(next) => {
              replace({ teams: next });
              onHandedOver?.();
            }}
          />
        ))}
      </ul>
    </div>
  );
}
