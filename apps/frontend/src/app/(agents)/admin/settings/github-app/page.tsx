'use client';

import Link from 'next/link';
import { useSearchParams } from 'next/navigation';
import { Suspense, useEffect, useRef, useState, type FormEvent } from 'react';

import { useDocumentTitle } from '@/components/DocumentTitle';
import { useAuth } from '@/components/providers';
import { hasAgentPermission } from '@/components/providers/AuthProvider';
import { callbackAlreadyUsed, markCallbackUsed } from '@/components/features/agents/githubReturn';
import { getAgentAdminSettings } from '@/lib/api/adminSettings';
import {
  finishGitHubAppManifest,
  postManifestToGitHub,
  startGitHubAppManifest,
  type GitHubAppCreated,
} from '@/lib/api/adminGitHubApp';
import { getErrorMessage } from '@/lib/utils/errors';

import { ADMIN_PAGE, AdminPageHeader } from '../../AdminPageHeader';
import { INTEGRATIONS_SETTINGS } from '../githubAppLinks';

/** GitHub refuses a longer App name. */
const MAX_NAME = 34;

interface Current {
  appId: string;
  installUrl: string;
  defaultName: string;
}

function BackLink() {
  return (
    <Link href={INTEGRATIONS_SETTINGS} className="ui-button ui-button-secondary min-h-11 px-5">
      Back to Integrations settings
    </Link>
  );
}

function defaultAppName(siteName: string): string {
  return `${siteName.trim() || 'Cloud'} Agents`.slice(0, MAX_NAME);
}

/** The administrator's choices, posted to GitHub as this deployment's manifest. */
function CreateForm() {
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
    getAgentAdminSettings(controller.signal)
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
  }, []);

  const submit = async (event: FormEvent) => {
    event.preventDefault();
    // `required` lets a login of only spaces through, and the server reads an
    // empty login as the administrator's own account: the App would have been
    // created there, not on the organization chosen.
    const owner = ownerKind === 'organization' ? organization.trim() : '';
    if (ownerKind === 'organization' && !owner) {
      setError("Enter the organization's GitHub login, such as my-org.");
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
      <p role="alert" className="mt-6 text-sm text-status-error">
        {error}
      </p>
    ) : (
      <p role="status" className="mt-6 text-sm text-muted">
        Loading settings…
      </p>
    );
  }

  const configured = current.appId !== '';
  const inputClass = 'ui-input min-h-11 w-full';
  return (
    <form
      onSubmit={(event) => void submit(event)}
      className="mt-6 max-w-2xl border-t border-border pt-5"
    >
      <h2 className="text-sm font-semibold leading-6 text-foreground">Create the GitHub App</h2>
      <p className="mt-2 text-sm leading-6 text-secondary">
        GitHub registers the App with the permissions and callback this deployment needs, then sends
        you back here. Its ID, OAuth client, private key and installation link are saved together;
        nothing is copied by hand.
      </p>
      {configured && (
        <div className="mt-4 border-l-2 border-status-warning pl-4 text-sm text-status-warning">
          <p>
            This deployment already uses GitHub App {current.appId}. Creating another replaces it:
            every user connects GitHub and installs the new App again.
          </p>
          <label className="mt-3 flex items-center gap-2 font-medium">
            <input
              type="checkbox"
              checked={replace}
              onChange={(event) => setReplace(event.target.checked)}
            />
            Replace the current App
          </label>
        </div>
      )}
      <label className="mt-5 block text-sm font-medium" htmlFor="github-app-name">
        App name
      </label>
      <input
        id="github-app-name"
        className={`${inputClass} mt-1`}
        value={name}
        maxLength={MAX_NAME}
        required
        onChange={(event) => setName(event.target.value)}
      />
      <p className="mt-1 text-xs text-secondary">
        Unique on GitHub. Users see it when they connect and in agents&apos; commits.
      </p>
      <fieldset className="mt-5">
        <legend className="text-sm font-medium">Owner</legend>
        <label className="mt-2 flex items-center gap-2 text-sm">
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
            className={`${inputClass} mt-2`}
            placeholder="my-org"
            value={organization}
            required
            onChange={(event) => setOrganization(event.target.value)}
          />
        )}
        <label className="mt-2 flex items-center gap-2 text-sm">
          <input
            type="radio"
            name="owner"
            checked={ownerKind === 'account'}
            onChange={() => setOwnerKind('account')}
          />
          My own GitHub account
        </label>
      </fieldset>
      <label className="mt-5 flex items-start gap-2 text-sm">
        <input
          type="checkbox"
          className="mt-1"
          checked={isPublic}
          onChange={(event) => setIsPublic(event.target.checked)}
        />
        <span>
          Any GitHub account can install it
          <span className="block text-xs text-secondary">
            Needed for users to install it on their own accounts. Leave it off for an App used only
            on the owner&apos;s repositories.
          </span>
        </span>
      </label>
      {error && (
        <p role="alert" className="mt-4 text-sm text-status-error">
          {error}
        </p>
      )}
      <div className="mt-6 flex flex-wrap gap-3">
        <button
          type="submit"
          disabled={busy || (configured && !replace)}
          className="ui-button ui-button-primary min-h-11 px-5 disabled:opacity-50"
        >
          {busy ? 'Opening GitHub…' : 'Continue on GitHub'}
        </button>
        <BackLink />
      </div>
    </form>
  );
}

/** Where GitHub sends the administrator back: its one-time code beside this service's state. */
function Finish({ code, state }: { code: string; state: string }) {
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
      .catch((cause: unknown) => setError(getErrorMessage(cause)));
  }, [code, state]);

  if (error) {
    return (
      <div className="mt-6 max-w-2xl border-t border-border pt-5">
        <h2 className="text-sm font-semibold leading-6 text-foreground">
          The GitHub App was not saved
        </h2>
        <p role="alert" className="mt-2 text-sm text-status-error">
          {error}
        </p>
        <div className="mt-6">
          <BackLink />
        </div>
      </div>
    );
  }
  if (!created) {
    return (
      <p role="status" className="mt-6 text-sm text-muted">
        Saving the GitHub App…
      </p>
    );
  }
  return (
    <div className="mt-6 max-w-2xl border-t border-border pt-5">
      <h2 className="text-sm font-semibold leading-6 text-foreground">{created.name} is set up</h2>
      <p className="mt-2 text-sm leading-6 text-secondary">
        App {created.app_id}
        {created.owner ? `, owned by ${created.owner},` : ''} is saved with its private key and
        OAuth client. Users can now connect GitHub from Integrations.
      </p>
      <p className="mt-2 text-sm leading-6 text-secondary">
        Next, install it on the accounts or organizations whose repositories agents should work on.
      </p>
      <div className="mt-6 flex flex-wrap gap-3">
        <a
          href={created.install_url}
          target="_blank"
          rel="noopener noreferrer"
          className="ui-button ui-button-primary min-h-11 px-5"
        >
          Install the App
        </a>
        <BackLink />
      </div>
    </div>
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
      <section className={ADMIN_PAGE}>
        <AdminPageHeader
          section="GitHub App"
          description="Let users connect GitHub and agents work on their repositories."
        />
        <Suspense fallback={null}>
          <SetupInner />
        </Suspense>
      </section>
    </div>
  );
}
