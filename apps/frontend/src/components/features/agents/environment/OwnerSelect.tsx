'use client';

import { FormField } from '@/components/ui/FormField';
import { useT } from '@/components/providers';
import { Select } from '@/components/ui/Select';
import type { EnvironmentTeam } from '@/lib/api/environments';

/** Whose a new environment or copy is: yours, or a team's you own or administer. */
export function OwnerSelect({
  label,
  teams,
  value,
  onChange,
}: {
  label: string;
  teams: EnvironmentTeam[];
  /** A team's id, or empty for your own. */
  value: string;
  onChange: (teamId: string) => void;
}) {
  const t = useT();
  return (
    <FormField label={label}>
      <Select
        className="ui-input block w-full"
        value={value}
        onValueChange={onChange}
        options={[
          { value: '', label: t('environment.ownerSelf') },
          ...teams.map((team) => ({
            value: team.id,
            label: t('environment.ownerTeam', { team: team.name }),
          })),
        ]}
      />
    </FormField>
  );
}
