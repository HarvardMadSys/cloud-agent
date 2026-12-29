'use client';

import { useState } from 'react';
import { useAuth, useT } from '@/components/providers';
import { ErrorText } from '@/components/ui/ErrorText';
import { FormField } from '@/components/ui/FormField';
import { LoadingLine } from '@/components/ui/LoadingLine';
import {
  PROFILE_NAME_MAX_LENGTH,
  profileName,
  splitName,
} from '@/components/features/profile/accountName';
import { useUserProfile } from '@/components/features/profile/useUserProfile';
import { getUserProfile, saveUserProfile } from '@/lib/api/userProfile';
import { useAction } from '@/lib/useAction';
import { useMountedRef } from '@/lib/useMountedRef';

/**
 * Whether a team would know the signed-in account only by its id, as one made through the sign-in
 * provider or with a phone number that has no profile name.
 */
function useMissingName() {
  const { user } = useAuth().state;
  const identity = user?.identity;
  const unnamed = Boolean(
    identity && !identity.email && !identity.user_name && !identity.login_name,
  );
  const { profile, loading } = useUserProfile(unnamed ? user?.id : undefined);
  return {
    loading: unnamed && loading && !profile,
    // A profile that cannot be read does not keep anyone from asking to join.
    missing: unnamed && profile !== null && !profileName(profile),
  };
}

/** Saves the name to the profile, unless it got one meanwhile. */
async function saveName(name: string) {
  const latest = await getUserProfile();
  if (profileName(latest)) return;
  await saveUserProfile({ ...splitName(name), expected_revision: latest.revision });
}

/** Asks to join with the open link, first giving a name to an account that has none. */
export function JoinRequestForm({ busy, onRequest }: { busy: boolean; onRequest: () => void }) {
  const t = useT();
  const { loading, missing } = useMissingName();
  const [name, setName] = useState('');
  const { busy: saving, error, run, clear } = useAction(() => t('teams.join.nameNotSaved'));
  // Another link opened while the name is saved mounts a new form: this one then asks nothing.
  const mounted = useMountedRef();
  const nameThenRequest = async () => {
    if (!name.trim()) return;
    // The name is worth keeping even if the link turns out to be dead.
    if ((await run(() => saveName(name))) && mounted.current) onRequest();
  };

  if (loading) return <LoadingLine>{t('teams.loading')}</LoadingLine>;
  const held = busy || saving !== false;
  return (
    <form
      className="contents"
      onSubmit={(event) => {
        event.preventDefault();
        if (held) return;
        if (missing) void nameThenRequest();
        else onRequest();
      }}
    >
      <p className="text-sm leading-6 text-secondary">{t('teams.join.explain')}</p>
      {missing ? (
        <FormField label={t('teams.join.yourName')}>
          <input
            id="applicant-name"
            className="ui-input w-full"
            autoComplete="name"
            required
            pattern=".*\S.*"
            maxLength={PROFILE_NAME_MAX_LENGTH}
            value={name}
            onChange={(event) => {
              setName(event.target.value);
              clear();
            }}
          />
        </FormField>
      ) : null}
      {error ? (
        <ErrorText role="alert" className="text-sm">
          {error}
        </ErrorText>
      ) : null}
      <button
        type="submit"
        className="ui-button ui-button-primary ui-button-held min-h-11 flex-1 px-5"
        aria-disabled={held}
        aria-busy={held}
      >
        {held ? t('teams.join.requesting') : t('teams.join.request')}
      </button>
    </form>
  );
}
