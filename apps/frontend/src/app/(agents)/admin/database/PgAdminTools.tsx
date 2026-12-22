import Link from 'next/link';
import { useEffect, useRef, useState, type FormEvent } from 'react';
import { getDatabaseTools, setupPgAdmin, type DatabaseTools } from '@/lib/api/adminDatabase';
import { APIError, getErrorMessage } from '@/lib/utils/errors';
import { FINE_PRINT, SECTION_HEADING } from '../console';
import { accessDenied } from '../shared';
import { trackedRequest, type DatabaseAccessProps } from './requests';

const ERROR = 'text-sm text-status-error';

/**
 * Admin → Database: pgAdmin. The page reads its state once and draws it in two
 * places: the link beside its heading when pgAdmin can be opened, and at the
 * foot of the page what it is, its first setup, and why it cannot be opened
 * when it cannot.
 */
export function usePgAdmin({ trackRequest, onDenied }: DatabaseAccessProps) {
  const [tools, setTools] = useState<DatabaseTools | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(true);
  const [reload, setReload] = useState(0);
  const [starting, setStarting] = useState(false);

  useEffect(() => {
    const { controller, release } = trackedRequest(trackRequest);
    let timer: ReturnType<typeof setTimeout> | undefined;
    let polls = 0;
    setLoading(true);
    setError(null);
    async function refresh() {
      if (controller.signal.aborted) return;
      try {
        const next = await getDatabaseTools(controller.signal);
        if (controller.signal.aborted) return;
        setTools(next);
        if (next.enabled && !next.available && !next.setup_required && polls++ < 40) {
          timer = setTimeout(() => void refresh(), 3000);
        }
      } catch (cause: unknown) {
        if (controller.signal.aborted) return;
        if (accessDenied(cause)) onDenied();
        else setError(getErrorMessage(cause));
      } finally {
        if (!controller.signal.aborted) setLoading(false);
      }
    }
    void refresh();
    return () => {
      controller.abort();
      clearTimeout(timer);
      release();
    };
  }, [trackRequest, onDenied, reload]);

  return {
    tools,
    error,
    loading,
    starting,
    checkAgain: () => setReload((value) => value + 1),
    created: (next: DatabaseTools) => {
      setTools(next);
      setStarting(true);
      setReload((value) => value + 1);
    },
  };
}

export type PgAdminState = ReturnType<typeof usePgAdmin>;

/** The link, offered only when pgAdmin can be opened. */
export function PgAdminLink({ pgAdmin }: { pgAdmin: PgAdminState }) {
  const { tools } = pgAdmin;
  if (!tools?.available || !tools.url) return null;
  return (
    <a
      href={tools.url}
      target="_blank"
      rel="noopener noreferrer"
      className="ui-button ui-button-secondary min-h-11"
    >
      Open pgAdmin
      <span aria-hidden="true">↗</span>
    </a>
  );
}

export function PgAdminNotes({
  pgAdmin,
  trackRequest,
  onDenied,
}: DatabaseAccessProps & { pgAdmin: PgAdminState }) {
  const { tools, error, loading, starting } = pgAdmin;
  return (
    <section className="flex max-w-3xl flex-col gap-2 border-t border-border pt-5">
      <h2 className={SECTION_HEADING}>pgAdmin</h2>
      <p className={FINE_PRINT}>Open pgAdmin for SQL queries and PostgreSQL server management.</p>
      {loading && (
        <p role="status" className="text-sm text-secondary">
          Checking pgAdmin…
        </p>
      )}
      {error && (
        <p role="alert" className={ERROR}>
          {error}
        </p>
      )}
      {tools?.enabled === false && <NotEnabled restoreUrl={tools.restore_url} />}
      {tools?.enabled && tools.setup_required && (
        <SetupForm
          trackRequest={trackRequest}
          onCreated={pgAdmin.created}
          onDenied={onDenied}
          onConflict={pgAdmin.checkAgain}
        />
      )}
      {tools?.enabled && !tools.available && !tools.setup_required && (
        <p role="status" className="text-sm text-status-warning">
          {starting
            ? 'Starting pgAdmin… This page will update when it is ready.'
            : 'pgAdmin is temporarily unavailable. Try again shortly.'}
        </p>
      )}
      {tools?.available && tools.url && (
        <p className={FINE_PRINT}>
          Opens in a new tab. Sign in with your pgAdmin account; database connections use your
          PostgreSQL credentials.
        </p>
      )}
      {!loading && (error || (tools && !tools.available && !tools.setup_required)) && (
        <button
          type="button"
          onClick={pgAdmin.checkAgain}
          className="ui-button ui-button-ghost min-h-11 self-start text-accent underline"
        >
          Check again
        </button>
      )}
    </section>
  );
}

function SetupForm({
  trackRequest,
  onCreated,
  onDenied,
  onConflict,
}: {
  trackRequest: DatabaseAccessProps['trackRequest'];
  onCreated: (tools: DatabaseTools) => void;
  onDenied: () => void;
  onConflict: () => void;
}) {
  const [email, setEmail] = useState('');
  const [password, setPassword] = useState('');
  const [confirmation, setConfirmation] = useState('');
  const [creating, setCreating] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const request = useRef<ReturnType<typeof trackedRequest> | null>(null);
  useEffect(
    () => () => {
      request.current?.controller.abort();
      request.current?.release();
    },
    [],
  );

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (request.current || creating) return;
    if (password !== confirmation) {
      setError('The passwords must match.');
      return;
    }
    const pending = trackedRequest(trackRequest);
    const { controller } = pending;
    request.current = pending;
    setCreating(true);
    setError(null);
    try {
      const next = await setupPgAdmin(email, password, controller.signal);
      if (controller.signal.aborted) return;
      setPassword('');
      setConfirmation('');
      onCreated(next);
    } catch (cause: unknown) {
      if (controller.signal.aborted) return;
      if (accessDenied(cause)) {
        onDenied();
      } else if (cause instanceof APIError && cause.statusCode === 409) {
        onConflict();
      } else {
        setError(getErrorMessage(cause));
      }
    } finally {
      pending.release();
      if (request.current === pending) request.current = null;
      if (!controller.signal.aborted) setCreating(false);
    }
  }

  const inputClass = 'ui-input mt-2 block min-h-11 w-full';
  return (
    <form onSubmit={(event) => void submit(event)} className="mt-2 max-w-md space-y-4">
      <p className="text-sm leading-6 text-secondary">
        Set up pgAdmin for the first time. Choose the administrator account you will use to sign in.
      </p>
      <label className="block text-sm font-medium text-foreground">
        Administrator email
        <input
          type="email"
          autoComplete="username"
          required
          maxLength={254}
          disabled={creating}
          value={email}
          onChange={(event) => setEmail(event.target.value)}
          className={inputClass}
        />
      </label>
      <label className="block text-sm font-medium text-foreground">
        Password
        <input
          type="password"
          autoComplete="new-password"
          required
          minLength={12}
          maxLength={256}
          disabled={creating}
          value={password}
          onChange={(event) => setPassword(event.target.value)}
          aria-describedby="pgadmin-password-help"
          className={inputClass}
        />
      </label>
      <p id="pgadmin-password-help" className="text-xs text-secondary">
        Use at least 12 characters.
      </p>
      <label className="block text-sm font-medium text-foreground">
        Confirm password
        <input
          type="password"
          autoComplete="new-password"
          required
          minLength={12}
          maxLength={256}
          disabled={creating}
          value={confirmation}
          onChange={(event) => setConfirmation(event.target.value)}
          className={inputClass}
        />
      </label>
      {error && (
        <p role="alert" className={ERROR}>
          {error}
        </p>
      )}
      <button
        type="submit"
        disabled={creating}
        className="ui-button ui-button-primary min-h-11 px-5"
      >
        {creating ? 'Setting up pgAdmin…' : 'Set up pgAdmin'}
      </button>
    </form>
  );
}

/** Why pgAdmin is not offered: never enabled, or set up with its setting cleared since. */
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
      pgAdmin was set up for this deployment, but its <strong>Private pgAdmin URL</strong> is empty.
      Set it to <code>{restoreUrl}</code> under Database tools in{' '}
      <Link href="/admin/settings" className="text-accent underline">
        Settings
      </Link>{' '}
      to open pgAdmin here.
    </p>
  );
}
