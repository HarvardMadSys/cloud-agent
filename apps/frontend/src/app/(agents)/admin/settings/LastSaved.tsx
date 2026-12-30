'use client';

import type { SettingChange } from '@/lib/api/adminConfiguration';

import { useAdminView } from '../adminKept';
import { describeActorByName } from '../audit/actors';
import { recentSaves } from '../reads/settings';
import { Time } from '../shared';
import { useAdminRead } from '../useAdminRead';

/** The settings' own read says so. */
const ignoreDenied = () => {};

/** Who saved it: a person by name, and access that belongs to nobody as what it is. */
export function Actor({ by }: { by: NonNullable<SettingChange['by']> }) {
  const { label, title } = describeActorByName(by, null);
  return <span title={title}>{label}</span>;
}

/** When the settings of one stored document were saved last, and by whom. */
export function LastSaved({
  document,
  revision,
}: {
  document: string;
  /** Differs once something was saved. */
  revision: number;
}) {
  const view = useAdminView(recentSaves, 1, document);
  const { data, error } = useAdminRead(view, revision, ignoreDenied);
  if (!data) return <p>{error ? `Could not read when it was saved last: ${error}` : 'Loading…'}</p>;
  const last = data.changes[0];
  if (!last) return <p>Never saved.</p>;
  return (
    <p>
      Last saved {last.at ? <Time value={last.at} /> : null}{' '}
      {last.by ? (
        <>
          by <Actor by={last.by} />
        </>
      ) : null}
    </p>
  );
}
