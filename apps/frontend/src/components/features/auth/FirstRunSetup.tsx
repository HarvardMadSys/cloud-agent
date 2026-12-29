'use client';
// First-run setup: the one-time code from the control plane's startup log creates the first
// administrator, who then confirms the site address and adds the first server.
import { useState, type FormEvent } from 'react';
import { FormField } from '@/components/ui/FormField';
import { useAuth } from '@/components/providers/AuthProvider';
import { useT } from '@/components/providers/LocaleProvider';
import { createSetupAdmin, type AuthOptions } from '@/lib/api/accounts';
import { announceSession } from '@/lib/auth/sessionSync';
import { leaving, useAction } from '@/lib/useAction';
import { AccountFrame, AccountNotice, AccountSteps, BackToLogin } from './AccountFrame';
import { NewPasswordFields } from './NewPasswordFields';
import { checkNewPassword } from './passwordPolicy';
import { SiteAddressStep } from './SiteAddressStep';
import { useAuthOptions } from './useAuthOptions';
import '@/lib/i18n/dictionaries/accountParity';

const FINISH = '/admin/servers';

function SetupSteps({ current }: { current: number }) {
  const t = useT();
  return (
    <AccountSteps
      steps={[t('setup.stepAdmin'), t('setup.stepSite'), t('setup.stepServer')]}
      current={current}
    />
  );
}

export function FirstRunSetup() {
  const { state } = useAuth();
  const options = useAuthOptions();
  const [step, setStep] = useState<'admin' | 'site'>('admin');
  // After a reload the administrator comes back to the steps left; anyone else is told an
  // administrator exists.
  const resume = options?.setup_required === false && state.user?.is_local_admin === true;
  if (step === 'site' || resume)
    return (
      <SiteAddressStep
        steps={<SetupSteps current={1} />}
        onDone={() => {
          window.location.assign(FINISH);
          return leaving();
        }}
      />
    );
  return <AdministratorStep options={options} onCreated={() => setStep('site')} />;
}

function AdministratorStep({
  options,
  onCreated,
}: {
  options: AuthOptions | null;
  onCreated: () => void;
}) {
  const t = useT();
  const [code, setCode] = useState('');
  const [loginName, setLoginName] = useState('');
  const [displayName, setDisplayName] = useState('');
  const [password, setPassword] = useState('');
  const [confirm, setConfirm] = useState('');
  const { busy, error, run } = useAction();
  function submit(event: FormEvent) {
    event.preventDefault();
    void run(async () => {
      checkNewPassword(password, confirm);
      const user = await createSetupAdmin({
        setup_code: code.trim(),
        login_name: loginName.trim(),
        password,
        display_name: displayName.trim() || undefined,
      });
      announceSession(user.id);
      onCreated();
    });
  }
  if (options && !options.setup_required)
    return (
      <AccountFrame title={t('setup.title')}>
        <AccountNotice>{t('setup.done')}</AccountNotice>
        <BackToLogin />
      </AccountFrame>
    );
  return (
    <AccountFrame
      title={t('setup.title')}
      description={t('setup.description')}
      steps={<SetupSteps current={0} />}
    >
      <form className="space-y-4" onSubmit={submit}>
        {error && <AccountNotice error>{error}</AccountNotice>}
        <FormField label={t('setup.code')}>
          <input
            id="setup-code"
            className="ui-input w-full font-mono"
            autoComplete="off"
            required
            maxLength={64}
            value={code}
            onChange={(e) => setCode(e.target.value)}
          />
        </FormField>
        <FormField label={t('setup.loginName')}>
          <input
            id="login-name"
            className="ui-input w-full"
            autoComplete="username"
            autoCapitalize="none"
            required
            pattern="[a-zA-Z0-9][a-zA-Z0-9_.\-]{2,31}"
            maxLength={32}
            value={loginName}
            onChange={(e) => setLoginName(e.target.value)}
          />
        </FormField>
        <FormField label={t('signup.name')}>
          <input
            id="display-name"
            className="ui-input w-full"
            maxLength={50}
            value={displayName}
            onChange={(e) => setDisplayName(e.target.value)}
          />
        </FormField>
        <NewPasswordFields
          password={password}
          confirm={confirm}
          onPassword={setPassword}
          onConfirm={setConfirm}
        />
        <button
          className="ui-button ui-button-primary ui-button-held w-full"
          aria-disabled={busy}
          aria-busy={busy}
        >
          {busy ? t('account.saving') : t('setup.create')}
        </button>
      </form>
    </AccountFrame>
  );
}
