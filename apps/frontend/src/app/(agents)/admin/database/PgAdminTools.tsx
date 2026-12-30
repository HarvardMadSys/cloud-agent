import Link from 'next/link';
import { useEffect, useRef, useState, type FormEvent } from 'react';
import { FormField } from '@/components/ui/FormField';
import { ExternalIcon } from '@/components/features/settings/icons';
import { useSignedInAccount } from '@/components/providers/AuthProvider';
import { setupPgAdmin, type DatabaseTools } from '@/lib/api/adminDatabase';
import { APIError, getErrorMessage } from '@/lib/utils/errors';
import { Button, buttonClass } from '@/components/ui/Button';
import { ErrorText } from '@/components/ui/ErrorText';
import { LoadingLine } from '@/components/ui/LoadingLine';
import { Section } from '@/components/ui/Section';
import { useAgainAfterChange } from '../adminKept';
import { settingHref } from '../settings/subjects';
import { databaseTools } from '../reads/database';
import { settingsChanged, settingsChangeFailed } from '../adminReads';
import { accessDenied } from '../shared';

export function usePgAdmin(onDenied: () => void) {
  const account = useSignedInAccount();
  const [tools, setTools] = useState<DatabaseTools | null>(() => databaseTools.last(account));
  const [error, setError] = useState<string | null>(null);
  /** Not while an answer kept from the last visit is shown. */
  const [loading, setLoading] = useState(tools === null);
  /** An answer or a failure, which another check does not undo. */
  const [answered, setAnswered] = useState(tools !== null);
  const [reload, setReload] = useState(0);
  const [starting, setStarting] = useState(false);

  useEffect(() => {
    let left = false;
    let timer: ReturnType<typeof setTimeout> | undefined;
    let polls = 0;
    setError(null);
    async function refresh() {
      try {
        const next = await databaseTools.read(account);
        if (left) return;
        setTools(next);
        if (next.enabled && !next.available && !next.setup_required && polls++ < 40) {
          timer = setTimeout(() => void refresh(), 3000);
        }
      } catch (cause: unknown) {
        if (left) return;
        if (accessDenied(cause)) onDenied();
        else setError(getErrorMessage(cause));
      } finally {
        if (!left) {
          setLoading(false);
          setAnswered(true);
        }
      }
    }
    void refresh();
    return () => {
      left = true;
      clearTimeout(timer);
    };
  }, [account, onDenied, reload]);
  useAgainAfterChange(() => setReload((value) => value + 1));

  const checkAgain = () => {
    setLoading(true);
    setReload((value) => value + 1);
  };

  return {
    tools,
    error: error && tools ? `${error} What follows is from the previous check.` : error,
    loading,
    answered,
    /** Whether it has a button. */
    offered: Boolean(tools?.available && tools.url),
    starting,
    checkAgain,
    created: (next: DatabaseTools) => {
      databaseTools.keep(account, next);
      setTools(next);
      setStarting(true);
      checkAgain();
    },
  };
}

export type PgAdminState = ReturnType<typeof usePgAdmin>;

export function PgAdminLink({ pgAdmin }: { pgAdmin: PgAdminState }) {
  const { tools } = pgAdmin;
  if (!pgAdmin.offered || !tools?.url) return null;
  return (
    <a
      href={tools.url}
      target="_blank"
      rel="noopener noreferrer"
      className={buttonClass('secondary')}
    >
      Open pgAdmin
      <ExternalIcon />
    </a>
  );
}

/** What keeps pgAdmin from opening, and its set-up. Nothing is said while it opens. */
export function PgAdminNotes({
  pgAdmin,
  onDenied,
}: {
  pgAdmin: PgAdminState;
  onDenied: () => void;
}) {
  const { tools, error, loading } = pgAdmin;
  if (!error && (!tools || tools.available)) return null;
  return (
    <Section title="pgAdmin" className="max-w-3xl">
      <div className="flex flex-col items-start gap-3">
        {loading && <LoadingLine>Checking pgAdmin…</LoadingLine>}
        {error && (
          <ErrorText role="alert" className="text-sm">
            {error}
          </ErrorText>
        )}
        {tools && !tools.enabled && <NotEnabled restoreUrl={tools.restore_url} />}
        {tools?.enabled && !tools.available && (
          <NotReady pgAdmin={pgAdmin} setUp={Boolean(tools.setup_required)} onDenied={onDenied} />
        )}
        {!loading && (error || (tools && !tools.available && !tools.setup_required)) && (
          <Button size="sm" onClick={pgAdmin.checkAgain}>
            Check again
          </Button>
        )}
      </div>
    </Section>
  );
}

/** pgAdmin is enabled and does not answer: it was never set up, is starting, or is down. */
function NotReady({
  pgAdmin,
  setUp,
  onDenied,
}: {
  pgAdmin: PgAdminState;
  /** Whether it still has to be set up. */
  setUp: boolean;
  onDenied: () => void;
}) {
  if (setUp) {
    return (
      <SetupForm onCreated={pgAdmin.created} onDenied={onDenied} onConflict={pgAdmin.checkAgain} />
    );
  }
  return (
    <p role="status" className="text-sm text-status-warning">
      {pgAdmin.starting
        ? 'Starting pgAdmin… This page will update when it is ready.'
        : 'pgAdmin is temporarily unavailable. Try again shortly.'}
    </p>
  );
}

function SetupForm({
  onCreated,
  onDenied,
  onConflict,
}: {
  onCreated: (tools: DatabaseTools) => void;
  onDenied: () => void;
  onConflict: () => void;
}) {
  const account = useSignedInAccount();
  const [email, setEmail] = useState('');
  const [password, setPassword] = useState('');
  const [confirmation, setConfirmation] = useState('');
  const [creating, setCreating] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const request = useRef<AbortController | null>(null);
  useEffect(() => () => request.current?.abort(), []);

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (request.current) return;
    if (password !== confirmation) {
      setError('The passwords must match.');
      return;
    }
    const controller = new AbortController();
    request.current = controller;
    setCreating(true);
    setError(null);
    try {
      const next = await setupPgAdmin(email, password, controller.signal);
      // The server saves pgAdmin's address in the settings.
      settingsChanged(account);
      if (controller.signal.aborted) return;
      setPassword('');
      setConfirmation('');
      onCreated(next);
    } catch (cause: unknown) {
      // It saves the address before the steps that can fail.
      settingsChangeFailed(account, cause, controller.signal);
      if (controller.signal.aborted) return;
      if (accessDenied(cause)) {
        onDenied();
      } else if (cause instanceof APIError && cause.statusCode === 409) {
        onConflict();
      } else {
        setError(getErrorMessage(cause));
      }
    } finally {
      if (request.current === controller) request.current = null;
      if (!controller.signal.aborted) setCreating(false);
    }
  }

  return (
    <form onSubmit={(event) => void submit(event)} className="w-full max-w-md space-y-4">
      <p className="text-sm leading-6 text-secondary">
        Choose the account you will sign in to pgAdmin with.
      </p>
      <FormField label="Administrator email">
        <input
          type="email"
          autoComplete="username"
          required
          maxLength={254}
          disabled={creating}
          value={email}
          onChange={(event) => setEmail(event.target.value)}
          className="ui-input w-full"
        />
      </FormField>
      <FormField label="Password" hint="Use at least 12 characters.">
        <input
          type="password"
          autoComplete="new-password"
          required
          minLength={12}
          maxLength={256}
          disabled={creating}
          value={password}
          onChange={(event) => setPassword(event.target.value)}
          className="ui-input w-full"
        />
      </FormField>
      <FormField label="Confirm password">
        <input
          type="password"
          autoComplete="new-password"
          required
          minLength={12}
          maxLength={256}
          disabled={creating}
          value={confirmation}
          onChange={(event) => setConfirmation(event.target.value)}
          className="ui-input w-full"
        />
      </FormField>
      {error && (
        <ErrorText role="alert" className="text-sm">
          {error}
        </ErrorText>
      )}
      <Button type="submit" look="primary" busy={creating}>
        {creating ? 'Setting up pgAdmin…' : 'Set up pgAdmin'}
      </Button>
    </form>
  );
}

/** pgAdmin was never enabled, or was set up with its setting cleared since. */
function NotEnabled({ restoreUrl }: { restoreUrl?: string | null }) {
  if (!restoreUrl) {
    return (
      <p role="status" className="text-sm text-secondary">
        pgAdmin has not been enabled for this deployment. Contact your deployment administrator.
      </p>
    );
  }
  return (
    <p role="status" className="text-sm text-status-warning">
      pgAdmin was set up for this deployment, but <strong>pgAdmin, private address</strong> is
      empty. Set it to <code>{restoreUrl}</code> under Database access in{' '}
      <Link href={settingHref('pgadmin_url')} className="text-accent underline">
        Settings
      </Link>{' '}
      to open pgAdmin here.
    </p>
  );
}
