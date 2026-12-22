'use client';
// The signed-in local account's own settings, adapted from HybridInference
// app/dashboard/settings (EmailBindForm, PhoneAuthForm purpose="bind", the
// change/set password form with OwnerPhoneCode, and DangerZone/DeleteAccount).
// Each change is proven again as the account signs in: its password, or a
// code sent to its verified phone when it has none. Every row shows what the
// account has; its form opens in place only when asked for, and closing it
// unmounts the form, so nothing typed into it (a password, a code) is kept.
// The phone and sign-in provider rows are in AccountSignInRows, and the
// pieces every row is built from in AccountRowParts.
import { useCallback, useEffect, useState, type FormEvent } from 'react';
import { useT } from '@/components/providers/LocaleProvider';
import { AvatarImage } from '@/components/features/profile/AvatarImage';
import { accountDisplayName } from '@/components/features/profile/accountName';
import { useUserProfile } from '@/components/features/profile/useUserProfile';
import {
  SettingsBadge,
  SettingsGroup,
  SettingsLoading,
  SettingsSection,
  StatusText,
} from '@/components/features/settings/layout';
import type { AccountIdentity, AuthOptions } from '@/lib/api/accounts';
import {
  changePassword,
  deleteOwnAccount,
  getOwnAccount,
  requestEmailBind,
  type OwnerProof,
} from '@/lib/api/accountSelf';
import { announceSession } from '@/lib/auth/sessionSync';
import { getErrorMessage } from '@/lib/utils/errors';
import { AccountField, AccountNotice } from './AccountFrame';
import {
  AccountRow,
  ActionError,
  FormActions,
  OwnerProofFields,
  escapeCancels,
  useAction,
  type FormProps,
  type RowProps,
} from './AccountRowParts';
import { PhoneRow, ProviderRow } from './AccountSignInRows';
import { NewPasswordFields } from './NewPasswordFields';
import { validNewPassword } from './passwordPolicy';
import { useAuthOptions } from './useAuthOptions';

function PasswordForm({
  account,
  options,
  onChanged,
  onDone,
  onCancel,
}: FormProps & {
  account: AccountIdentity;
  options: AuthOptions | null;
  onChanged: () => void;
}) {
  const t = useT();
  const { error, code, setError, busy, run } = useAction();
  const [proof, setProof] = useState<OwnerProof>({});
  const [password, setPassword] = useState('');
  const [confirm, setConfirm] = useState('');
  function submit(event: FormEvent) {
    event.preventDefault();
    if (!validNewPassword(password)) return setError(t('account.passwordRules'));
    if (password !== confirm) return setError(t('account.passwordMismatch'));
    void run(async () => {
      await changePassword({
        old_password: proof.password,
        phone_code: proof.phone_code,
        new_password: password,
      });
      onDone(t('security.passwordChanged'));
      onChanged();
    });
  }
  return (
    <form className="space-y-3" onSubmit={submit} onKeyDown={escapeCancels(busy, onCancel)}>
      <ActionError error={error} code={code} provider={options?.sign_in_provider} />
      <OwnerProofFields
        account={account}
        purpose="set_password"
        proof={proof}
        onProof={setProof}
        onError={setError}
        siteKey={options?.turnstile_site_key}
      />
      <NewPasswordFields
        password={password}
        confirm={confirm}
        label={account.has_password ? t('security.newPassword') : undefined}
        onPassword={setPassword}
        onConfirm={setConfirm}
      />
      <FormActions submit={t('security.savePassword')} busy={busy} onCancel={onCancel} />
    </form>
  );
}

function EmailForm({
  account,
  options,
  onDone,
  onCancel,
}: FormProps & { account: AccountIdentity; options: AuthOptions | null }) {
  const t = useT();
  const { error, code, setError, busy, run } = useAction();
  const [proof, setProof] = useState<OwnerProof>({});
  const [email, setEmail] = useState('');
  function submit(event: FormEvent) {
    event.preventDefault();
    void run(async () => {
      const answer = await requestEmailBind(email.trim(), proof);
      onDone(
        answer.email_verified
          ? t('security.emailAlready')
          : t('security.emailSent', { email: answer.email }),
      );
    });
  }
  return (
    <form className="space-y-3" onSubmit={submit} onKeyDown={escapeCancels(busy, onCancel)}>
      <ActionError error={error} code={code} provider={options?.sign_in_provider} />
      <AccountField id="new-email" label={t('security.newEmail')}>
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
      </AccountField>
      <OwnerProofFields
        account={account}
        purpose="bind_email"
        proof={proof}
        onProof={setProof}
        onError={setError}
        siteKey={options?.turnstile_site_key}
      />
      <FormActions submit={t('security.sendLink')} busy={busy} onCancel={onCancel} />
    </form>
  );
}

function DeleteForm({
  account,
  options,
  onCancel,
}: FormProps & { account: AccountIdentity; options: AuthOptions | null }) {
  const t = useT();
  const { error, code, setError, busy, run } = useAction();
  const [proof, setProof] = useState<OwnerProof>({});
  const [confirm, setConfirm] = useState('');
  function submit(event: FormEvent) {
    event.preventDefault();
    void run(async () => {
      await deleteOwnAccount(confirm.trim(), proof);
      announceSession(null);
      window.location.assign('/login');
    });
  }
  return (
    <form className="space-y-3" onSubmit={submit} onKeyDown={escapeCancels(busy, onCancel)}>
      <ActionError error={error} code={code} provider={options?.sign_in_provider} />
      <AccountField
        id="delete-confirm"
        label={t('security.typeToConfirm', { label: account.label })}
      >
        <input
          id="delete-confirm"
          className="ui-input w-full"
          autoComplete="off"
          required
          value={confirm}
          onChange={(e) => setConfirm(e.target.value)}
        />
      </AccountField>
      <OwnerProofFields
        account={account}
        purpose="delete_account"
        proof={proof}
        onProof={setProof}
        onError={setError}
        siteKey={options?.turnstile_site_key}
      />
      <FormActions
        submit={t('security.delete')}
        busy={busy}
        danger
        disabled={confirm.trim().toLowerCase() !== account.label.toLowerCase()}
        onCancel={onCancel}
      />
    </form>
  );
}

/**
 * Who the account is, as the account menu shows it: one name
 * (`accountDisplayName`) and one picture, the uploaded photo or the account's
 * companion. Until the profile answers, or without one, the sign-up name or
 * how it signs in, with its initial.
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
          {isAdmin && <SettingsBadge>{t('security.administrator')}</SettingsBadge>}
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

function PasswordRow({ account, options, onChanged }: RowProps) {
  const t = useT();
  if (!account.has_password && !account.phone && !account.provider_linked) return null;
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

export function AccountSecurity({
  isAdmin = false,
  userId,
}: {
  isAdmin?: boolean;
  /** The signed-in account, whose profile gives the header its name and picture. */
  userId?: string;
}) {
  const t = useT();
  const options = useAuthOptions();
  const [account, setAccount] = useState<AccountIdentity | null>(null);
  const [error, setError] = useState<string | null>(null);
  const load = useCallback(async () => {
    try {
      setAccount(await getOwnAccount());
    } catch (cause) {
      setError(getErrorMessage(cause));
    }
  }, []);
  useEffect(() => {
    void load();
  }, [load]);
  const reload = () => void load();
  if (error)
    return (
      <div className="mt-8">
        <AccountNotice error>{error}</AccountNotice>
      </div>
    );
  if (!account)
    return (
      <SettingsSection>
        <SettingsLoading>{t('common.loading')}</SettingsLoading>
      </SettingsSection>
    );
  return (
    <>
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
