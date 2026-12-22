'use client';

import Link from 'next/link';
import { useSearchParams } from 'next/navigation';
import { Suspense, useEffect, useRef, useState, type FormEvent } from 'react';

import { FormField } from '@/components/ui/FormField';
import { useDocumentTitle } from '@/components/DocumentTitle';
import { useAuth } from '@/components/providers';
import { hasAgentPermission, useSignedInAccount } from '@/components/providers/AuthProvider';
import { callbackAlreadyUsed, markCallbackUsed } from '@/components/features/agents/githubReturn';
import {
  finishGitHubAppManifest,
  postManifestToGitHub,
  startGitHubAppManifest,
  type GitHubAppCreated,
} from '@/lib/api/adminGitHubApp';
import { appQueryClient } from '@/lib/query/appQueryClient';
import { getErrorMessage } from '@/lib/utils/errors';
import { ErrorText } from '@/components/ui/ErrorText';

import { readAdminSettings, settingsChanged } from '../../adminReads';
import { ADMIN_PAGE, AdminPageHeader } from '../../AdminPageHeader';
import { DETAIL_COLUMN, PAGE_STACK, Section } from '../../console';
import { BUTTON } from '../../shared';
import { SETTING_HELP, SETTING_LABEL, SETTING_ROW } from '../settingRows';
import { INTEGRATIONS_SETTINGS } from '../githubAppLinks';

/** GitHub refuses a longer App name. */
const MAX_NAME = 34;

interface Current {
  appId: string;
  installUrl: string;
  defaultName: string;
}

/** What a section says under its heading, before its rows or its actions. */
const LEAD = 'text-sm leading-6 text-secondary';
/** A section's buttons, under a hairline. */
const ACTIONS = 'mt-2 flex flex-wrap gap-3 border-t border-border/60 pt-4';

function BackLink() {
  return (
    <Link href={INTEGRATIONS_SETTINGS} className={`${BUTTON} px-5`}>
      Back to Integrations settings
    </Link>
  );
}

function defaultAppName(siteName: string): string {
  return `${siteName.trim() || 'Cloud'} Agents`.slice(0, MAX_NAME);
}

/** The administrator's choices, posted to GitHub as this deployment's manifest. */
function CreateForm() {
  const account = useSignedInAccount();
  const [current, setCurrent] = useState<Current | null>(null);
  const [name, setName] = useState('');
  const [ownerKind, setOwnerKind] = useState<'account' | 'organization'>('organization');
  const [organization, setOrganization] = useState('');
  const [isPublic, setIsPublic] = useState(true);
  const [replace, setReplace] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    const controller = new AbortController();
    // Read again, not taken as another page read them: they say whether an App is replaced.
    readAdminSettings(appQueryClient, account, controller.signal)
      .then((snapshot) => {
        const text = (key: string) => String(snapshot.values[key] ?? '').trim();
        const next = {
          appId: text('github_app_id'),
          installUrl: text('github_app_install_url'),
          defaultName: defaultAppName(text('site.app_name')),
        };
        setCurrent(next);
        setName((value) => value || next.defaultName);
      })
      .catch((cause: unknown) => {
        if (!controller.signal.aborted) setError(getErrorMessage(cause));
      });
    return () => controller.abort();
  }, [account]);

  const submit = async (event: FormEvent) => {
    event.preventDefault();
    // `required` lets a login of only spaces through, and the server reads an
    // empty login as the administrator's own account: the App would have been
    // created there, not on the organization chosen.
    const owner = ownerKind === 'organization' ? organization.trim() : '';
    if (ownerKind === 'organization' && !owner) {
      setError('Enter the organization’s GitHub login, such as my-org.');
      return;
    }
    setBusy(true);
    setError(null);
    try {
      const started = await startGitHubAppManifest({
        name,
        organization: owner,
        public: isPublic,
        replace,
      });
      postManifestToGitHub(started);
    } catch (cause) {
      setError(getErrorMessage(cause));
      setBusy(false);
    }
  };

  if (!current) {
    return error ? (
      <ErrorText role="alert" className="text-sm">
        {error}
      </ErrorText>
    ) : (
      <p role="status" className="text-sm text-muted">
        Loading settings…
      </p>
    );
  }

  const configured = current.appId !== '';
  const inputClass = 'ui-input w-full';
  return (
    <form onSubmit={(event) => void submit(event)}>
      <Section id="github-app-create-heading" title="Create the GitHub App">
        <p className={LEAD}>
          GitHub registers the App with the permissions and callback this deployment needs, then
          sends you back here. Its ID, OAuth client, private key and installation link are saved
          together; nothing is copied by hand.
        </p>
        <div className="mt-2">
          {configured && (
            <label className={SETTING_ROW}>
              <span className="min-w-0">
                <span className={SETTING_LABEL}>Replace the current App</span>
                <span className="mt-0.5 block text-xs leading-5 text-status-warning">
                  This deployment already uses GitHub App {current.appId}. Creating another replaces
                  it: every user connects GitHub and installs the new App again.
                </span>
              </span>
              <span className="flex items-start sm:pt-1">
                <input
                  type="checkbox"
                  aria-label="Replace the current App"
                  checked={replace}
                  onChange={(event) => setReplace(event.target.checked)}
                />
              </span>
            </label>
          )}
          <FormField
            layout="setting"
            label="App name"
            hint="Unique on GitHub. Users see it when they connect and in agents’ commits."
          >
            <input
              id="github-app-name"
              className={inputClass}
              value={name}
              maxLength={MAX_NAME}
              required
              onChange={(event) => setName(event.target.value)}
            />
          </FormField>
          <fieldset className={SETTING_ROW}>
            <legend className="sr-only">Owner</legend>
            <span aria-hidden="true" className={`${SETTING_LABEL} sm:pt-3`}>
              Owner
            </span>
            <div className="min-w-0">
              <label className="flex min-h-11 items-center gap-2 text-sm">
                <input
                  type="radio"
                  name="owner"
                  checked={ownerKind === 'organization'}
                  onChange={() => setOwnerKind('organization')}
                />
                An organization I manage
              </label>
              {ownerKind === 'organization' && (
                <input
                  aria-label="Organization login"
                  className={`${inputClass} mb-1`}
                  placeholder="my-org"
                  value={organization}
                  required
                  onChange={(event) => setOrganization(event.target.value)}
                />
              )}
              <label className="flex min-h-11 items-center gap-2 text-sm">
                <input
                  type="radio"
                  name="owner"
                  checked={ownerKind === 'account'}
                  onChange={() => setOwnerKind('account')}
                />
                My own GitHub account
              </label>
            </div>
          </fieldset>
          <label className={SETTING_ROW}>
            <span className="min-w-0">
              <span className={SETTING_LABEL}>Any GitHub account can install it</span>
              <span className={`block ${SETTING_HELP}`}>
                Needed for users to install it on their own accounts. Leave it off for an App used
                only on the owner’s repositories.
              </span>
            </span>
            <span className="flex items-start sm:pt-1">
              <input
                type="checkbox"
                aria-label="Any GitHub account can install it"
                checked={isPublic}
                onChange={(event) => setIsPublic(event.target.checked)}
              />
            </span>
          </label>
        </div>
        {error && (
          <ErrorText role="alert" className="mt-2 text-sm">
            {error}
          </ErrorText>
        )}
        <div className={ACTIONS}>
          <button
            type="submit"
            disabled={busy || (configured && !replace)}
            className="ui-button ui-button-primary px-5 disabled:opacity-50"
          >
            {busy ? 'Opening GitHub…' : 'Continue on GitHub'}
          </button>
          <BackLink />
        </div>
      </Section>
    </form>
  );
}

/** Where GitHub sends the administrator back: its one-time code beside this service's state. */
function Finish({ code, state }: { code: string; state: string }) {
  const account = useSignedInAccount();
  const started = useRef(false);
  const [created, setCreated] = useState<GitHubAppCreated | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    // Strict Mode replays effects in development, and a code works once.
    if (started.current) return;
    started.current = true;
    if (callbackAlreadyUsed(state)) {
      window.location.replace(INTEGRATIONS_SETTINGS);
      return;
    }
    finishGitHubAppManifest(code, state)
      .then((result) => {
        markCallbackUsed(state);
        setCreated(result);
      })
      .catch((cause: unknown) => setError(getErrorMessage(cause)))
      .finally(() => settingsChanged(account));
  }, [code, state, account]);

  if (error) {
    return (
      <Section
        id="github-app-result-heading"
        title={<span className="text-status-error">The GitHub App was not saved</span>}
      >
        <p role="alert" className="text-sm leading-6 text-foreground">
          {error}
        </p>
        <div className={ACTIONS}>
          <BackLink />
        </div>
      </Section>
    );
  }
  if (!created) {
    return (
      <p role="status" className="text-sm text-muted">
        Saving the GitHub App…
      </p>
    );
  }
  return (
    <Section id="github-app-result-heading" title={`${created.name} is set up`}>
      <p className={LEAD}>
        App {created.app_id}
        {created.owner ? `, owned by ${created.owner},` : ''} is saved with its private key and
        OAuth client. Users can now connect GitHub from Integrations.
      </p>
      <p className={`${LEAD} mt-2`}>
        Next, install it on the accounts or organizations whose repositories agents should work on.
      </p>
      <div className={ACTIONS}>
        <a
          href={created.install_url}
          target="_blank"
          rel="noopener noreferrer"
          className="ui-button ui-button-primary px-5"
        >
          Install the App
        </a>
        <BackLink />
      </div>
    </Section>
  );
}

function SetupInner() {
  const params = useSearchParams();
  const code = params?.get('code') ?? '';
  const state = params?.get('state') ?? '';
  return code && state ? <Finish code={code} state={state} /> : <CreateForm />;
}

export default function GitHubAppSetupPage() {
  const { state } = useAuth();
  // Outside the admin navigation, which names the other admin pages.
  useDocumentTitle({ key: 'pageTitle.admin.githubApp' });
  if (!hasAgentPermission(state.user?.agent_access, 'agent.admin')) {
    return (
      <section lang="en" className={ADMIN_PAGE}>
        <p role="alert" className="mt-6 text-sm text-secondary">
          Only administrators can set up the GitHub App.
        </p>
      </section>
    );
  }
  return (
    <div lang="en" className="min-w-0 flex-1 overflow-y-auto">
      <section className={`${ADMIN_PAGE} ${PAGE_STACK}`}>
        <AdminPageHeader
          section="GitHub App"
          description="Let users connect GitHub and agents work on their repositories."
        />
        <div className={`${DETAIL_COLUMN} max-w-[720px]`}>
          <Suspense fallback={null}>
            <SetupInner />
          </Suspense>
        </div>
      </section>
    </div>
  );
}
