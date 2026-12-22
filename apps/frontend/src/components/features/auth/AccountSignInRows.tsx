'use client';
// The ways into the account besides its password: its phone number and its
// link to the deployment's sign-in provider. Adding or removing either is a
// change of how the account signs in, so each form asks for the owner's proof
// as changing the password does, and the server refuses to remove the last
// way in. Adapted from HybridInference app/dashboard/settings (PhoneAuthForm
// purpose="bind"); removing a number and the provider link are this
// service's own.
import { useEffect, useState, type FormEvent } from 'react';
import { useT } from '@/components/providers/LocaleProvider';
import type { AccountIdentity, AuthOptions } from '@/lib/api/accounts';
import {
  bindPhone,
  removePhone,
  startProviderLink,
  unlinkProvider,
  type OwnerProof,
} from '@/lib/api/accountSelf';
import { departure } from '@/lib/utils/tripReturn';
import { leaveFor } from '../agents/githubAccess';
import { StatusText } from '@/components/features/settings/layout';
import {
  AccountRow,
  ActionError,
  FormActions,
  OwnerProofFields,
  RowNotice,
  escapeCancels,
  useAction,
  type FormProps,
  type RowProps,
} from './AccountRowParts';
import { PhoneCodeFields } from './PhoneCodeFields';
import { useProviderRefusal } from './ProviderSignIn';
import { arrivedLinked, clearLinkedFlag, rememberProviderTrip } from './providerTrip';

/**
 * A number and the `bind` code sent to it, confirmed by the owner: a number is
 * another way to sign in, and it has no code to confirm that with until it is
 * bound.
 */
function PhoneForm({ account, options, onChanged, onDone, onCancel }: FormProps & RowProps) {
  const t = useT();
  const { error, code: refusal, setError, busy, run } = useAction();
  const [proof, setProof] = useState<OwnerProof>({});
  const [phone, setPhone] = useState('');
  const [code, setCode] = useState('');
  function submit(event: FormEvent) {
    event.preventDefault();
    void run(async () => {
      await bindPhone(phone.trim(), code, proof);
      onDone(t('security.phoneBound'));
      onChanged();
    });
  }
  return (
    <form className="space-y-3" onSubmit={submit} onKeyDown={escapeCancels(busy, onCancel)}>
      <ActionError error={error} code={refusal} provider={options?.sign_in_provider} />
      <PhoneCodeFields
        purpose="bind"
        phone={phone}
        code={code}
        onPhone={setPhone}
        onCode={setCode}
        onError={setError}
        defaultCountryCode={options?.phone.default_country_code}
        siteKey={options?.turnstile_site_key}
      />
      <OwnerProofFields
        account={account}
        purpose="bind"
        proof={proof}
        onProof={setProof}
        onError={setError}
        siteKey={options?.turnstile_site_key}
      />
      <FormActions
        submit={t('security.bindPhone')}
        busy={busy}
        disabled={code.length !== 6}
        onCancel={onCancel}
      />
    </form>
  );
}

/** Removes the number, confirmed by the owner; the server refuses while it is the only way in. */
function PhoneRemoveForm({ account, options, onChanged, onDone, onCancel }: FormProps & RowProps) {
  const t = useT();
  const { error, code, setError, busy, run } = useAction();
  const [proof, setProof] = useState<OwnerProof>({});
  function submit(event: FormEvent) {
    event.preventDefault();
    void run(async () => {
      await removePhone(proof);
      onDone(t('security.phoneRemoved'));
      onChanged();
    });
  }
  return (
    <form className="space-y-3" onSubmit={submit} onKeyDown={escapeCancels(busy, onCancel)}>
      <ActionError error={error} code={code} provider={options?.sign_in_provider} />
      <p className="text-sm text-secondary">{t('security.removePhoneExplain')}</p>
      <OwnerProofFields
        account={account}
        purpose="remove_phone"
        proof={proof}
        onProof={setProof}
        onError={setError}
        siteKey={options?.turnstile_site_key}
      />
      <FormActions submit={t('security.removePhoneName')} busy={busy} danger onCancel={onCancel} />
    </form>
  );
}

/** The account's number: added with a code to it, removed while another way in remains. */
export function PhoneRow({ account, options, onChanged }: RowProps) {
  const t = useT();
  if (!account.phone && !options?.phone.enabled) return null;
  return (
    <AccountRow
      label={t('security.phoneLabel')}
      value={
        account.phone ? (
          <>
            <span className="min-w-0 break-all">{account.phone}</span>
            <StatusText tone="success">{t('security.verified')}</StatusText>
          </>
        ) : (
          t('security.notAdded')
        )
      }
      action={account.phone ? t('security.remove') : t('security.add')}
      actionName={account.phone ? t('security.removePhoneName') : t('security.bindPhone')}
      form={(props) =>
        account.phone ? (
          <PhoneRemoveForm account={account} options={options} onChanged={onChanged} {...props} />
        ) : (
          <PhoneForm account={account} options={options} onChanged={onChanged} {...props} />
        )
      }
    />
  );
}

/**
 * Proven as for any change of how the account signs in, off to the provider
 * to sign in there; the callback links the account the owner signs in with to
 * this one and returns to this page.
 */
function ProviderLinkForm({
  account,
  options,
  name,
  onCancel,
}: FormProps & { account: AccountIdentity; options: AuthOptions | null; name: string }) {
  const t = useT();
  const { error, setError, busy, run } = useAction(
    useProviderRefusal('providerSignIn.linkStartFailed'),
  );
  const [proof, setProof] = useState<OwnerProof>({});
  function submit(event: FormEvent) {
    event.preventDefault();
    void run(async () => {
      const trip = departure(await startProviderLink(proof));
      if (!trip.moved) rememberProviderTrip({ kind: 'link', returnTo: window.location.pathname });
      leaveFor(trip.to);
    });
  }
  return (
    <form className="space-y-3" onSubmit={submit} onKeyDown={escapeCancels(busy, onCancel)}>
      {error && <RowNotice error>{error}</RowNotice>}
      <p className="text-sm text-secondary">{t('providerSignIn.linkExplain', { name })}</p>
      <OwnerProofFields
        account={account}
        purpose="link_provider"
        proof={proof}
        onProof={setProof}
        onError={setError}
        siteKey={options?.turnstile_site_key}
      />
      <FormActions
        submit={t('providerSignIn.linkContinue', { name })}
        busy={busy}
        onCancel={onCancel}
      />
    </form>
  );
}

/**
 * Unlinks the provider's account, confirmed by the owner as linking it was;
 * the server refuses while it is the only way to sign in.
 */
function ProviderUnlinkForm({
  account,
  options,
  name,
  onChanged,
  onDone,
  onCancel,
}: FormProps & RowProps & { name: string }) {
  const t = useT();
  const { error, setError, busy, run } = useAction(useProviderRefusal('common.failed'));
  const [proof, setProof] = useState<OwnerProof>({});
  function submit(event: FormEvent) {
    event.preventDefault();
    void run(async () => {
      await unlinkProvider(proof);
      onDone(t('providerSignIn.unlinked', { name }));
      onChanged();
    });
  }
  return (
    <form className="space-y-3" onSubmit={submit} onKeyDown={escapeCancels(busy, onCancel)}>
      {error && <RowNotice error>{error}</RowNotice>}
      <p className="text-sm text-secondary">{t('providerSignIn.unlinkExplain', { name })}</p>
      <OwnerProofFields
        account={account}
        purpose="unlink_provider"
        proof={proof}
        onProof={setProof}
        onError={setError}
        siteKey={options?.turnstile_site_key}
      />
      <FormActions submit={t('providerSignIn.unlink')} busy={busy} danger onCancel={onCancel} />
    </form>
  );
}

/** The provider's account, linked or not. Says once that a link was just made. */
function ProviderLinkRow({ account, options, name, onChanged }: RowProps & { name: string }) {
  const t = useT();
  const [justLinked] = useState(arrivedLinked);
  useEffect(() => {
    if (justLinked) clearLinkedFlag();
  }, [justLinked]);
  const linked = account.provider_linked === true;
  return (
    <AccountRow
      label={name}
      value={
        linked ? (
          <StatusText tone="success">{t('providerSignIn.linked')}</StatusText>
        ) : (
          t('providerSignIn.notLinked')
        )
      }
      action={linked ? t('providerSignIn.unlink') : t('providerSignIn.link')}
      actionName={t(linked ? 'providerSignIn.unlinkName' : 'providerSignIn.linkName', { name })}
      initialNotice={justLinked && linked ? t('providerSignIn.linkedNotice', { name }) : null}
      form={(props) =>
        linked ? (
          <ProviderUnlinkForm
            account={account}
            options={options}
            name={name}
            onChanged={onChanged}
            {...props}
          />
        ) : (
          <ProviderLinkForm account={account} options={options} name={name} {...props} />
        )
      }
    />
  );
}

/** Only on a deployment with a sign-in provider. */
export function ProviderRow({ account, options, onChanged }: RowProps) {
  const provider = options?.sign_in_provider;
  if (!provider) return null;
  return (
    <ProviderLinkRow
      account={account}
      options={options}
      name={provider.name}
      onChanged={onChanged}
    />
  );
}
