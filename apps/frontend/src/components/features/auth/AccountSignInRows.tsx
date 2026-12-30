'use client';
// The ways into the account besides its password: its phone number and its link to the deployment's
// sign-in provider. The server refuses to remove the last way in.
import { useEffect, useState } from 'react';
import { useT } from '@/components/providers/LocaleProvider';
import { useRead } from '@/components/providers/useRead';
import { providerModels } from '@/components/features/agents/accountReads';
import {
  bindPhone,
  openProviderAccount,
  removePhone,
  startProviderLink,
  unlinkProvider,
} from '@/lib/api/accountSelf';
import { leaving } from '@/lib/useAction';
import { departure } from '@/lib/utils/tripReturn';
import { leaveFor } from '../agents/githubAccess';
import { StatusText } from '@/components/ui/StatusText';
import { AccountRow, OwnerForm, type FormProps, type RowProps } from './AccountRowParts';
import { PhoneCodeFields } from './PhoneCodeFields';
import { useProviderRefusal, useRefusal } from './ProviderSignIn';
import { arrivedLinked, clearLinkedFlag, rememberProviderTrip } from './providerTrip';

/** Adds a number, confirmed by the `bind` code sent to it. */
function PhoneForm({ account, options, onChanged, onDone, onCancel }: FormProps & RowProps) {
  const t = useT();
  const [phone, setPhone] = useState('');
  const [code, setCode] = useState('');
  return (
    <OwnerForm
      account={account}
      options={options}
      purpose="bind"
      submit={t('security.bindPhone')}
      disabled={code.length !== 6}
      send={async (proof) => {
        await bindPhone(phone.trim(), code, proof);
        onDone(t('security.phoneBound'));
        onChanged();
      }}
      onCancel={onCancel}
    >
      {(fail) => (
        <PhoneCodeFields
          purpose="bind"
          phone={phone}
          code={code}
          onPhone={setPhone}
          onCode={setCode}
          onError={fail}
          defaultCountryCode={options?.phone.default_country_code}
          siteKey={options?.turnstile_site_key}
        />
      )}
    </OwnerForm>
  );
}

const REMOVE_PHONE_REFUSALS = { sign_in_method_kept: 'security.signInMethodKept' } as const;

function PhoneRemoveForm({ account, options, onChanged, onDone, onCancel }: FormProps & RowProps) {
  const t = useT();
  return (
    <OwnerForm
      account={account}
      options={options}
      purpose="remove_phone"
      submit={t('security.removePhoneName')}
      danger
      describe={useRefusal(REMOVE_PHONE_REFUSALS, 'common.failed')}
      send={async (proof) => {
        await removePhone(proof);
        onDone(t('security.phoneRemoved'));
        onChanged();
      }}
      onCancel={onCancel}
    >
      {() => <p className="text-sm text-secondary">{t('security.removePhoneExplain')}</p>}
    </OwnerForm>
  );
}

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
      form={(props) => {
        const Form = account.phone ? PhoneRemoveForm : PhoneForm;
        return <Form account={account} options={options} onChanged={onChanged} {...props} />;
      }}
    />
  );
}

/** Off to the provider; its callback links the account signed in there and returns here. */
function ProviderLinkForm({
  account,
  options,
  name,
  onCancel,
  allow = false,
}: ProviderFormProps & { allow?: boolean }) {
  const t = useT();
  return (
    <OwnerForm
      account={account}
      options={options}
      purpose="link_provider"
      submit={t('providerSignIn.linkContinue', { name })}
      describe={useProviderRefusal('providerSignIn.linkStartFailed')}
      send={async (proof) => {
        const trip = departure(await startProviderLink(proof));
        if (!trip.moved) rememberProviderTrip({ kind: 'link', returnTo: window.location.pathname });
        leaveFor(trip.to);
        await leaving();
      }}
      onCancel={onCancel}
    >
      {() => (
        <p className="text-sm text-secondary">
          {t(allow ? 'providerSignIn.allowExplain' : 'providerSignIn.linkExplain', { name })}
        </p>
      )}
    </OwnerForm>
  );
}

/** Off to the account the models use: its owner's sign-in there, or the page where they open it. */
function ProviderOpenForm({ account, options, name, onCancel }: ProviderFormProps) {
  const t = useT();
  return (
    <OwnerForm
      account={account}
      options={options}
      purpose="link_provider"
      submit={t('providerSignIn.linkContinue', { name })}
      describe={useProviderRefusal('providerSignIn.openFailed')}
      send={async (proof) => {
        leaveFor(await openProviderAccount(proof));
        await leaving();
      }}
      onCancel={onCancel}
    >
      {() => <p className="text-sm text-secondary">{t('providerSignIn.openExplain', { name })}</p>}
    </OwnerForm>
  );
}

function ProviderUnlinkForm({
  account,
  options,
  name,
  onChanged,
  onDone,
  onCancel,
}: ProviderFormProps) {
  const t = useT();
  return (
    <OwnerForm
      account={account}
      options={options}
      purpose="unlink_provider"
      submit={t('providerSignIn.unlink')}
      danger
      describe={useProviderRefusal('common.failed')}
      send={async (proof) => {
        await unlinkProvider(proof);
        onDone(t('providerSignIn.unlinked', { name }));
        onChanged();
      }}
      onCancel={onCancel}
    >
      {() => (
        <p className="text-sm text-secondary">{t('providerSignIn.unlinkExplain', { name })}</p>
      )}
    </OwnerForm>
  );
}

type ProviderFormProps = FormProps & RowProps & { name: string };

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
      form={(props) => {
        const Form = linked ? ProviderUnlinkForm : ProviderLinkForm;
        return (
          <Form account={account} options={options} name={name} onChanged={onChanged} {...props} />
        );
      }}
    />
  );
}

/**
 * Whether the linked account serves this account's models: allow it, or open it. Shown only where
 * the provider serves models here.
 */
function ProviderModelsRow({ account, options, name, onChanged }: RowProps & { name: string }) {
  const t = useT();
  // Unread, the row stays away: the link above it works without it.
  const { data: models } = useRead(providerModels, []);
  if (!models || models === 'off') return null;
  const given = models === 'given';
  return (
    <AccountRow
      label={t('providerSignIn.modelsLabel', { name })}
      value={
        given ? (
          <StatusText tone="success">{t('providerSignIn.modelsGiven')}</StatusText>
        ) : (
          t('providerSignIn.modelsNeeded')
        )
      }
      action={t(given ? 'providerSignIn.open' : 'providerSignIn.allow')}
      actionName={t(given ? 'providerSignIn.openName' : 'providerSignIn.allowName', { name })}
      form={(props) => {
        const row = { account, options, name, onChanged, ...props };
        return given ? <ProviderOpenForm {...row} /> : <ProviderLinkForm {...row} allow />;
      }}
    />
  );
}

export function ProviderRow({ account, options, onChanged }: RowProps) {
  const provider = options?.sign_in_provider;
  if (!provider) return null;
  return (
    <>
      <ProviderLinkRow
        account={account}
        options={options}
        name={provider.name}
        onChanged={onChanged}
      />
      {account.provider_linked && (
        <ProviderModelsRow
          account={account}
          options={options}
          name={provider.name}
          onChanged={onChanged}
        />
      )}
    </>
  );
}
