'use client';
// The signed-in local account's own settings. Each change is proven again (password, or a code to
// the verified phone). Closing a row's form unmounts it, so nothing typed into it is kept.
import { useCallback, useEffect, useRef, useState } from 'react';
import { FormField } from '@/components/ui/FormField';
import { useSignedInAccount } from '@/components/providers/AuthProvider';
import { useT } from '@/components/providers/LocaleProvider';
import { AvatarImage } from '@/components/features/profile/AvatarImage';
import { accountDisplayName } from '@/components/features/profile/accountName';
import { useUserProfile } from '@/components/features/profile/useUserProfile';
import {
  SettingsGroup,
  SettingsLoading,
  SettingsSection,
} from '@/components/features/settings/layout';
import { authOptions, ownAccount } from '@/components/features/settings/settingsReads';
import { Badge } from '@/components/ui/Badge';
import { StatusText } from '@/components/ui/StatusText';
import type { AccountIdentity, AuthOptions } from '@/lib/api/accounts';
import { changePassword, deleteOwnAccount, requestEmailBind } from '@/lib/api/accountSelf';
import { announceSession } from '@/lib/auth/sessionSync';
import { getErrorMessage } from '@/lib/utils/errors';
import { clearAccountDrafts } from './accountDrafts';
import { AccountNotice } from './AccountFrame';
import { AccountRow, OwnerForm, type FormProps, type RowProps } from './AccountRowParts';
import { PhoneRow, ProviderRow } from './AccountSignInRows';
import { NewPasswordFields } from './NewPasswordFields';
import { checkNewPassword } from './passwordPolicy';
import '@/lib/i18n/dictionaries/accountParity';

function PasswordForm({ account, options, onChanged, onDone, onCancel }: FormProps & RowProps) {
  const t = useT();
  const [password, setPassword] = useState('');
  const [confirm, setConfirm] = useState('');
  return (
    <OwnerForm
      account={account}
      options={options}
      purpose="set_password"
      submit={t('security.savePassword')}
      proofFirst
      send={async (proof) => {
        checkNewPassword(password, confirm);
        await changePassword({
          old_password: proof.password,
          phone_code: proof.phone_code,
          new_password: password,
        });
        onDone(t('security.passwordChanged'));
        onChanged();
      }}
      onCancel={onCancel}
    >
      {() => (
        <NewPasswordFields
          password={password}
          confirm={confirm}
          label={account.has_password ? t('security.newPassword') : undefined}
          onPassword={setPassword}
          onConfirm={setConfirm}
        />
      )}
    </OwnerForm>
  );
}

function EmailForm({
  account,
  options,
  onDone,
  onCancel,
}: FormProps & Omit<RowProps, 'onChanged'>) {
  const t = useT();
  const [email, setEmail] = useState('');
  return (
    <OwnerForm
      account={account}
      options={options}
      purpose="bind_email"
      submit={t('security.sendLink')}
      send={async (proof) => {
        const answer = await requestEmailBind(email.trim(), proof);
        onDone(
          answer.email_verified
            ? t('security.emailAlready')
            : t('security.emailSent', { email: answer.email }),
        );
      }}
      onCancel={onCancel}
    >
      {() => (
        <FormField label={t('security.newEmail')}>
          <input
            id="new-email"
            className="ui-input w-full"
            type="email"
            autoComplete="email"
            required
            maxLength={255}
            value={email}
            onChange={(e) => setEmail(e.target.value)}
          />
        </FormField>
      )}
    </OwnerForm>
  );
}

function DeleteForm({ account, options, onCancel }: FormProps & Omit<RowProps, 'onChanged'>) {
  const t = useT();
  const userId = useSignedInAccount();
  const [confirm, setConfirm] = useState('');
  return (
    <OwnerForm
      account={account}
      options={options}
      purpose="delete_account"
      submit={t('security.delete')}
      danger
      disabled={confirm.trim().toLowerCase() !== account.label.toLowerCase()}
      send={async (proof) => {
        await deleteOwnAccount(confirm.trim(), proof);
        clearAccountDrafts(userId);
        announceSession(null);
        window.location.assign('/login');
      }}
      onCancel={onCancel}
    >
      {() => (
        <FormField label={t('security.typeToConfirm', { label: account.label })}>
          <input
            id="delete-confirm"
            className="ui-input w-full"
            autoComplete="off"
            required
            value={confirm}
            onChange={(e) => setConfirm(e.target.value)}
          />
        </FormField>
      )}
    </OwnerForm>
  );
}

/**
 * Who the account is, as the account menu shows it: one name (`accountDisplayName`) and one
 * picture.
 */
function AccountSummary({
  account,
  isAdmin,
  userId,
}: {
  account: AccountIdentity;
  isAdmin: boolean;
  userId?: string;
}) {
  const t = useT();
  const { profile } = useUserProfile(userId);
  const name = accountDisplayName(profile, account.user_name, account.label);
  return (
    <div className="mt-8 flex items-center gap-3.5">
      <div
        aria-hidden="true"
        className="flex h-12 w-12 shrink-0 items-center justify-center overflow-hidden rounded-full bg-surface-muted text-lg font-medium text-foreground"
      >
        {profile ? (
          <AvatarImage
            imageDataUrl={profile.image_data_url}
            companionDataUrl={profile.companion_data_url || undefined}
          />
        ) : (
          <InitialAvatar name={name} />
        )}
      </div>
      <div className="min-w-0 flex-1">
        <p className="flex flex-wrap items-center gap-2 text-[15px] font-medium leading-5 text-foreground">
          <span className="min-w-0 break-all">{name}</span>
          {isAdmin && <Badge>{t('security.administrator')}</Badge>}
        </p>
        {name !== account.label && (
          <p className="mt-0.5 break-all text-[13px] leading-5 text-secondary">{account.label}</p>
        )}
      </div>
    </div>
  );
}

/** The name's initial, or a person where it has none, such as a phone number's "+". */
function InitialAvatar({ name }: { name: string }) {
  if (/^\p{L}/u.test(name)) return <>{name.charAt(0).toUpperCase()}</>;
  return (
    <svg
      className="h-5 w-5 text-muted"
      viewBox="0 0 24 24"
      fill="none"
      stroke="currentColor"
      strokeWidth={1.6}
    >
      <path
        d="M12 12a4 4 0 1 0 0-8 4 4 0 0 0 0 8ZM5 20a7 7 0 0 1 14 0"
        strokeLinecap="round"
        strokeLinejoin="round"
      />
    </svg>
  );
}

function EmailRow({ account, options }: Omit<RowProps, 'onChanged'>) {
  const t = useT();
  const canChange = options?.email_delivery !== false;
  return (
    <AccountRow
      label={t('security.emailLabel')}
      value={
        <>
          <span className="min-w-0 break-all">{account.email ?? t('security.notAdded')}</span>
          {account.email && (
            <StatusText tone={account.email_verified ? 'success' : 'neutral'}>
              {account.email_verified ? t('security.verified') : t('security.unverified')}
            </StatusText>
          )}
        </>
      }
      description={canChange ? undefined : t('security.emailUnavailable')}
      action={canChange ? (account.email ? t('security.change') : t('security.add')) : undefined}
      actionName={account.email ? t('security.changeEmail') : t('security.addEmail')}
      form={(props) => <EmailForm account={account} options={options} {...props} />}
    />
  );
}

/** What to add before a first password, of what this deployment can add; an email can reset it. */
function passwordNeeds(t: ReturnType<typeof useT>, options: AuthOptions | null) {
  if (options?.email_delivery !== false) return t('security.emailBeforePassword');
  return options.phone.enabled ? t('security.phoneBeforePassword') : undefined;
}

function PasswordRow({ account, options, onChanged }: RowProps) {
  const t = useT();
  if (!account.has_password && !account.phone && !account.provider_linked) return null;
  // With nothing to sign in by, a password would only be asked for at every change, and there is
  // no address to reset a forgotten one with.
  if (!account.has_password && !account.email && !account.login_name && !account.phone)
    return (
      <AccountRow
        label={t('security.passwordLabel')}
        value={t('security.passwordUnset')}
        description={passwordNeeds(t, options)}
      />
    );
  return (
    <AccountRow
      label={t('security.passwordLabel')}
      value={account.has_password ? t('security.passwordSet') : t('security.passwordUnset')}
      action={account.has_password ? t('security.change') : t('security.set')}
      actionName={account.has_password ? t('security.changePassword') : t('security.setPassword')}
      form={(props) => (
        <PasswordForm account={account} options={options} onChanged={onChanged} {...props} />
      )}
    />
  );
}

/** What this deployment's account pages offer; null until read, or when it cannot be. */
function useOwnAuthOptions(userId: string | undefined): AuthOptions | null {
  const [options, setOptions] = useState(() => authOptions.last(userId));
  useEffect(() => {
    let current = true;
    // A read that fails leaves the page on what it has, or on its defaults.
    authOptions.read(userId).then(
      (answer) => current && setOptions(answer),
      () => undefined,
    );
    return () => {
      current = false;
    };
  }, [userId]);
  return options;
}

export function AccountSecurity({
  isAdmin = false,
  userId,
}: {
  isAdmin?: boolean;
  /** The signed-in account, whose profile gives the header its name and picture. */
  userId?: string;
}) {
  const t = useT();
  const options = useOwnAuthOptions(userId);
  const [account, setAccount] = useState<AccountIdentity | null>(() => ownAccount.last(userId));
  const [error, setError] = useState<string | null>(null);
  // Only the read sent last may land: one from before a change would undo it on screen.
  const latest = useRef(0);
  const load = useCallback(
    async ({ opening = false }: { opening?: boolean } = {}) => {
      const request = ++latest.current;
      try {
        const answer = await (opening ? ownAccount.read(userId) : ownAccount.reread(userId));
        if (request !== latest.current) return;
        setAccount(answer);
        setError(null);
      } catch (cause) {
        if (request === latest.current) setError(getErrorMessage(cause));
      }
    },
    [userId],
  );
  useEffect(() => {
    void load({ opening: true });
  }, [load]);
  const reload = () => void load();
  const notice = error ? (
    <div className="mt-8">
      <AccountNotice error>{error}</AccountNotice>
    </div>
  ) : null;
  if (!account)
    return (
      notice ?? (
        <SettingsSection>
          <SettingsLoading>{t('common.loading')}</SettingsLoading>
        </SettingsSection>
      )
    );
  return (
    <>
      {notice}
      <AccountSummary account={account} isAdmin={isAdmin} userId={userId} />
      <SettingsSection title={t('security.signIn')}>
        <SettingsGroup>
          {account.login_name && (
            <AccountRow label={t('security.username')} value={account.login_name} />
          )}
          <EmailRow account={account} options={options} />
          <PhoneRow account={account} options={options} onChanged={reload} />
          <PasswordRow account={account} options={options} onChanged={reload} />
          <ProviderRow account={account} options={options} onChanged={reload} />
        </SettingsGroup>
      </SettingsSection>
      <SettingsSection title={t('security.dangerZone')}>
        <SettingsGroup>
          {/* The section's heading names the row. */}
          <AccountRow
            description={
              isAdmin ? t('security.adminCannotDelete') : t('security.deleteExplanation')
            }
            action={isAdmin ? undefined : t('security.deleteAction')}
            actionName={t('security.dangerZone')}
            danger
            form={(props) => <DeleteForm account={account} options={options} {...props} />}
          />
        </SettingsGroup>
      </SettingsSection>
    </>
  );
}
