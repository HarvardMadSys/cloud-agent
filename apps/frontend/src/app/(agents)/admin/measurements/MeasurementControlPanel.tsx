'use client';

// Runtime control of measurement collection. It shows the deployment's configuration, not which
// processes have applied it, and every fact after a write comes from the server's own snapshot. The
// section has no box (`contents`), so the page's heading row lays out its pieces.

import { StatusText, type StatusTone } from '@/components/ui/StatusText';
import {
  Fragment,
  useCallback,
  useEffect,
  useRef,
  useState,
  type FormEvent,
  type ReactNode,
} from 'react';

import { FIELD_LABEL, FormField } from '@/components/ui/FormField';
import { getAgentRunnerHosts, type AgentRunnerHost } from '@/lib/api/admin';
import { Select } from '@/components/ui/Select';
import {
  getProfilingControl,
  measurementOperationsFor,
  startProfilingRun,
  stopProfilingRun,
  type MeasurementOperationGroup,
  type ProfilingControlRun,
  type ProfilingControlSnapshot,
} from '@/lib/api/adminMeasurements';
import { getErrorMessage } from '@/lib/utils/errors';

import { FINE_PRINT, Notice } from '../console';
import { accessDenied, BUTTON, dateTime, INPUT, number, timeTitle } from '../shared';

const LIVE_POLL_MS = 5000;
const IDLE_POLL_MS = 30000;
/** The countdown is local between polls, so it has to tick on its own. */
const TICK_MS = 1000;

/** The host select's value for "All hosts"; the API takes a null target for it. */
const ALL_HOSTS = '\u0000all-hosts';

const OPERATION_GROUPS: { group: MeasurementOperationGroup; label: string }[] = [
  { group: 'sandbox_startup', label: 'Sandbox startup' },
  { group: 'terminal_open', label: 'Terminal opening' },
  { group: 'file_access', label: 'File access' },
];
const ALL_GROUP_NAMES = OPERATION_GROUPS.map(({ group }) => group);

/** A name not listed here is shown verbatim: hiding it would describe a different run. */
const OPERATION_WORDS: Record<string, string> = {
  'attempt.startup': 'Sandbox startup',
  'terminal.open': 'Terminal opening',
  'files.list': 'File access',
  'files.open': 'File access',
};

const WARNING = 'text-xs leading-5 text-status-warning';

/** Said beside the count it explains. */
const SAMPLE_NOTE =
  'A stored sample is one server-side record, and one terminal interaction can produce several.';

/**
 * "Measurement on" rather than "Measuring": it states the configuration, and does not claim that
 * samples are arriving.
 */
function statusLine(status: string): string {
  if (status === 'off') return 'Measurement off';
  if (status === 'on') return 'Measurement on';
  if (status === 'unmanaged') return 'Measurement set by deployment configuration';
  return 'Measurement unavailable';
}

function noSwitchReason(status: string): string | null {
  if (status === 'unmanaged') {
    return (
      'This deployment’s own configuration decides what is measured, so there is no switch ' +
      'here. It may still be collecting.'
    );
  }
  if (status === 'unavailable') {
    return 'This deployment is not set up for Admin control, so there is nothing to switch here.';
  }
  return null;
}

function stopWords(reason: string | null): string | null {
  return !reason || reason === 'stopped' || reason === 'stopped_by_admin' ? null : reason;
}

function sentence(text: string): string {
  const trimmed = text.trim();
  if (!trimmed) return '';
  const capital = `${trimmed.charAt(0).toUpperCase()}${trimmed.slice(1)}`;
  return /[.!?]$/.test(capital) ? capital : `${capital}.`;
}

function operationWords(operations: string[]): string {
  const words: string[] = [];
  for (const operation of operations) {
    const word = OPERATION_WORDS[operation] ?? operation;
    if (!words.includes(word)) words.push(word);
  }
  return words.length > 0 ? words.join(', ') : 'None selected';
}

function hostWords(run: ProfilingControlRun): string {
  return run.target?.host ? run.target.host : 'All hosts';
}

function mmss(totalSeconds: number): string {
  const minutes = Math.floor(totalSeconds / 60);
  const seconds = totalSeconds % 60;
  return `${String(minutes).padStart(2, '0')}:${String(seconds).padStart(2, '0')}`;
}

function newRequestId(): string {
  // Browsers offer `randomUUID` only on a secure origin.
  return (
    globalThis.crypto?.randomUUID?.() ??
    `measurement-${Date.now().toString(36)}-${Math.random().toString(36).slice(2)}`
  );
}

interface PanelSnapshot {
  control: ProfilingControlSnapshot;
  /** On `performance.now()`, so a clock adjustment cannot make the countdown move backwards. */
  expiresAtMs: number | null;
}

export function MeasurementControlPanel({
  onDenied,
  refreshKey,
}: {
  onDenied: () => void;
  refreshKey: number;
}) {
  const [snapshot, setSnapshot] = useState<PanelSnapshot | null>(null);
  const [loading, setLoading] = useState(true);
  const [readError, setReadError] = useState<string | null>(null);
  const [refreshFailed, setRefreshFailed] = useState(false);
  const [write, setWrite] = useState<'enable' | 'disable' | null>(null);
  const [actionError, setActionError] = useState<string | null>(null);
  const [changed, setChanged] = useState(false);

  const [formOpen, setFormOpen] = useState(false);
  const [groups, setGroups] = useState<MeasurementOperationGroup[]>(ALL_GROUP_NAMES);
  const [host, setHost] = useState('');

  const [hosts, setHosts] = useState<AgentRunnerHost[] | null>(null);
  const [hostsError, setHostsError] = useState<string | null>(null);

  const [nowMs, setNowMs] = useState(() => performance.now());

  /** The read in flight. */
  const readRequest = useRef<AbortController | null>(null);
  const writeRequest = useRef<AbortController | null>(null);
  const hasData = useRef(false);
  /** The command a retry would repeat, and the id that makes it one command. */
  const attempt = useRef<{ command: string; id: string } | null>(null);

  useEffect(
    () => () => {
      readRequest.current?.abort();
      writeRequest.current?.abort();
    },
    [],
  );

  useEffect(() => {
    const timer = setInterval(() => setNowMs(performance.now()), TICK_MS);
    return () => clearInterval(timer);
  }, []);

  const applyControl = useCallback((next: ProfilingControlSnapshot) => {
    hasData.current = true;
    // The clock is moved with the countdown: a poll landing just after a tick would otherwise
    // render 601 seconds for a 600-second deadline.
    const applied = performance.now();
    setSnapshot({
      control: next,
      expiresAtMs:
        next.run?.expires_at == null
          ? null
          : applied + Math.max(0, next.run.seconds_remaining) * 1000,
    });
    setNowMs(applied);
    setRefreshFailed(false);
  }, []);

  const load = useCallback(
    async (background: boolean) => {
      readRequest.current?.abort();
      const controller = new AbortController();
      readRequest.current = controller;
      if (!background) setLoading(true);
      setReadError(null);
      try {
        const next = await getProfilingControl(controller.signal);
        if (!controller.signal.aborted) applyControl(next);
      } catch (e) {
        if (controller.signal.aborted) return;
        if (accessDenied(e)) onDenied();
        else if (background && hasData.current) setRefreshFailed(true);
        else setReadError(getErrorMessage(e));
      } finally {
        if (readRequest.current === controller) readRequest.current = null;
        if (!controller.signal.aborted) setLoading(false);
      }
    },
    [applyControl, onDenied],
  );

  const live = snapshot !== null && snapshot.control.status === 'on';

  useEffect(() => {
    void load(hasData.current);
    const timer = setInterval(
      () => {
        // A tick that replaced a slower read would keep any answer from showing.
        if (document.hidden || readRequest.current !== null) return;
        void load(true);
      },
      live ? LIVE_POLL_MS : IDLE_POLL_MS,
    );
    return () => clearInterval(timer);
  }, [load, live, refreshKey]);

  useEffect(() => {
    const onVisibility = () => {
      if (document.hidden) return;
      void load(true);
    };
    document.addEventListener('visibilitychange', onVisibility);
    return () => document.removeEventListener('visibilitychange', onVisibility);
  }, [load]);

  // Read when the form is opened, not with every poll.
  useEffect(() => {
    if (!formOpen) return;
    const controller = new AbortController();
    setHostsError(null);
    getAgentRunnerHosts(controller.signal)
      .then((pool) => {
        if (controller.signal.aborted) return;
        setHosts(
          pool.hosts.filter(
            (item) => item.enrolled && ['online', 'draining'].includes(item.status),
          ),
        );
      })
      .catch((e: unknown) => {
        if (controller.signal.aborted) return;
        if (accessDenied(e)) onDenied();
        else setHostsError(getErrorMessage(e));
      });
    return () => controller.abort();
  }, [formOpen, onDenied]);

  const control = snapshot?.control ?? null;
  const busy = write !== null;
  const commandable = control?.configured && ['off', 'on'].includes(control.status);
  const activeRun =
    control?.configured && control.status === 'on' && control.run_active ? control.run : null;
  const collecting = activeRun !== null;
  const stoppedRun = control?.status === 'off' ? control.last_stopped_run : null;
  const secondsLeft =
    snapshot?.expiresAtMs == null
      ? null
      : Math.max(0, Math.ceil((snapshot.expiresAtMs - nowMs) / 1000));

  const toggleGroup = (group: MeasurementOperationGroup) => {
    setGroups((current) =>
      ALL_GROUP_NAMES.filter((name) =>
        name === group ? !current.includes(name) : current.includes(name),
      ),
    );
  };

  const openForm = () => {
    setActionError(null);
    setFormOpen(true);
  };

  const closeForm = () => {
    setActionError(null);
    setHostsError(null);
    setFormOpen(false);
  };

  /**
   * Sends one write, whose answer is the control's new state. One id per command, not per click: a
   * retry of the same `command` is the same command.
   */
  const send = async (
    kind: 'enable' | 'disable',
    command: string,
    request: (
      requestId: string,
      signal: AbortSignal,
    ) => Promise<{ control: ProfilingControlSnapshot }>,
  ) => {
    if (attempt.current?.command !== command) attempt.current = { command, id: newRequestId() };
    const controller = new AbortController();
    writeRequest.current = controller;
    setWrite(kind);
    setActionError(null);
    try {
      const response = await request(attempt.current.id, controller.signal);
      if (controller.signal.aborted) return;
      // A read that started before this answer would bring the old state back.
      readRequest.current?.abort();
      applyControl(response.control);
      setChanged(true);
      attempt.current = null;
      closeForm();
    } catch (e) {
      if (controller.signal.aborted) return;
      if (accessDenied(e)) onDenied();
      else setActionError(getErrorMessage(e));
    } finally {
      setWrite(null);
    }
  };

  const submitEnable = async (event: FormEvent) => {
    event.preventDefault();
    if (control === null || busy) return;
    if (groups.length === 0) {
      setActionError('Choose at least one thing to measure. Collection needs a selection.');
      return;
    }
    const operations = measurementOperationsFor(groups, control);
    if (operations.length === 0) {
      setActionError(
        'This deployment offers no operation for the groups you chose, so there is nothing to ' +
          'collect. Choose another group.',
      );
      return;
    }
    // Nothing is preselected, so an empty value is not an implicit "All hosts".
    if (host === '') {
      setActionError('Choose a host, or All hosts. Nothing is aimed at a host you did not pick.');
      return;
    }
    const command = {
      expected_revision: control.revision,
      operations,
      target: { host: host === ALL_HOSTS ? null : host },
      duration_seconds: null,
    };
    await send('enable', JSON.stringify(command), (request_id, signal) =>
      startProfilingRun({ request_id, ...command }, signal),
    );
  };

  const submitDisable = async () => {
    if (activeRun === null || busy) return;
    const { run_id } = activeRun;
    await send('disable', run_id, (request_id, signal) =>
      stopProfilingRun(run_id, { request_id }, signal),
    );
  };

  const buttonLabel = busy
    ? write === 'disable'
      ? 'Turning off…'
      : 'Turning on…'
    : collecting
      ? 'Turn off'
      : 'Turn on';
  const reason = control === null ? null : noSwitchReason(control.status);
  const tone: StatusTone = collecting
    ? 'success'
    : control?.status === 'off'
      ? 'neutral'
      : 'warning';

  return (
    <section className="contents" aria-labelledby="measurement-control-heading">
      <h3 id="measurement-control-heading" className="sr-only">
        Measurement collection
      </h3>
      {control === null ? (
        <p className="flex min-h-8 items-center text-sm text-secondary sm:ml-auto [@media(pointer:coarse)]:min-h-11">
          {loading
            ? 'Reading whether measurement is on…'
            : 'Could not read whether measurement is on.'}
        </p>
      ) : (
        <p className="flex min-h-8 min-w-0 items-center text-sm text-foreground sm:ml-auto [@media(pointer:coarse)]:min-h-11">
          <StatusText tone={tone}>
            <span
              className="font-medium text-foreground"
              title={control.sync_note ? sentence(control.sync_note) : undefined}
            >
              {statusLine(control.status)}
            </span>
          </StatusText>
        </p>
      )}
      {commandable && !formOpen && (
        <button
          className={BUTTON}
          type="button"
          disabled={busy}
          onClick={collecting ? submitDisable : openForm}
        >
          {buttonLabel}
        </button>
      )}

      {/* A line is kept for the last or the current run, which is read after the page is drawn. */}
      <div className="order-1 flex min-h-5 basis-full flex-col gap-2">
        <RunLine
          control={control}
          active={activeRun}
          stopped={stoppedRun}
          secondsLeft={secondsLeft}
        />

        {readError !== null && <Notice error>{readError}</Notice>}

        {refreshFailed && (
          <p className={WARNING}>Couldn’t refresh; showing the last successful read.</p>
        )}

        {reason !== null && <p className={FINE_PRINT}>{reason}</p>}

        {activeRun !== null && control?.stored_samples === 0 && (
          <p className={FINE_PRINT}>
            No samples yet. Use a sandbox, open a terminal or browse files, and they will appear
            below.
          </p>
        )}

        {changed && control !== null && control.sync_note !== '' && (
          <p className={FINE_PRINT}>{sentence(control.sync_note)}</p>
        )}

        {actionError !== null && <Notice error>{actionError}</Notice>}

        {formOpen && control !== null && (
          <form
            className="flex flex-wrap items-end gap-x-8 gap-y-4 border-t border-border pt-4"
            onSubmit={submitEnable}
          >
            <fieldset>
              <legend className={FIELD_LABEL}>Measure</legend>
              <div className="mt-2.5 flex flex-wrap gap-x-5 gap-y-2">
                {OPERATION_GROUPS.map(({ group, label }) => (
                  <label
                    key={group}
                    className="flex min-h-8 items-center gap-2 text-sm text-foreground [@media(pointer:coarse)]:min-h-11"
                  >
                    <input
                      type="checkbox"
                      checked={groups.includes(group)}
                      disabled={busy}
                      onChange={() => toggleGroup(group)}
                    />
                    {label}
                  </label>
                ))}
              </div>
            </fieldset>

            <FormField label="Host" className="w-60">
              <Select
                id="measurement-target-host"
                className={INPUT}
                value={host}
                disabled={busy}
                onValueChange={setHost}
                options={[
                  { value: '', label: 'Choose a host…' },
                  { value: ALL_HOSTS, label: 'All hosts' },
                  ...(hosts ?? []).map((option) => ({ value: option.host, label: option.host })),
                ]}
              />
            </FormField>

            <div className="flex items-center gap-2">
              <button className={BUTTON} type="submit" disabled={busy}>
                {busy ? 'Turning on…' : 'Turn on'}
              </button>
              <button className={BUTTON} type="button" disabled={busy} onClick={closeForm}>
                Cancel
              </button>
            </div>

            {hostsError !== null && (
              <p className={`basis-full ${WARNING}`}>
                {`Couldn’t read the host list (${hostsError}). All hosts is still offered.`}
              </p>
            )}
          </form>
        )}
      </div>
    </section>
  );
}

/** The separator is glued to the fact before it, so a narrow page wraps between facts. */
function DottedLine({ items }: { items: ReactNode[] }) {
  return (
    <>
      {items.map((item, index) => (
        <Fragment key={index}>
          {index > 0 && '\u00a0· '}
          {item}
        </Fragment>
      ))}
    </>
  );
}

function RunLine({
  control,
  active,
  stopped,
  secondsLeft,
}: {
  control: ProfilingControlSnapshot | null;
  active: ProfilingControlRun | null;
  stopped: ProfilingControlRun | null;
  secondsLeft: number | null;
}) {
  if (control === null || (active === null && stopped === null)) return null;
  return (
    <p className="text-sm leading-5 text-secondary first-letter:uppercase">
      {active !== null && <RunFacts control={control} run={active} secondsLeft={secondsLeft} />}
      {stopped !== null && <StoppedRun run={stopped} />}
    </p>
  );
}

function RunFacts({
  control,
  run,
  secondsLeft,
}: {
  control: ProfilingControlSnapshot;
  run: ProfilingControlRun;
  secondsLeft: number | null;
}) {
  const samples = control.stored_samples;
  const items: ReactNode[] = [
    <span key="operations">{operationWords(run.operations)}</span>,
    <span key="host">{hostWords(run)}</span>,
  ];
  if (run.started_at) {
    items.push(
      <span key="since" title={timeTitle(run.started_at)}>
        since {dateTime(run.started_at, { form: 'short' })}
      </span>,
    );
  }
  items.push(
    <span key="samples" className="cursor-help" title={SAMPLE_NOTE}>
      {number(samples)} sample{samples === 1 ? '' : 's'}
    </span>,
  );
  if (run.expires_at !== null) {
    items.push(
      <span key="expires" title={`Stops at ${timeTitle(run.expires_at)}`}>
        {secondsLeft === null ? 'stops at a set time' : `stops in ${mmss(secondsLeft)}`}
      </span>,
    );
  }
  return <DottedLine items={items} />;
}

function StoppedRun({ run }: { run: ProfilingControlRun }) {
  const why = stopWords(run.stop_reason);
  return (
    <span title={run.run_id}>
      {run.stopped_at
        ? `last run stopped ${dateTime(run.stopped_at, { form: 'short' })}`
        : 'last run stopped'}
      {why ? ` (${why})` : ''}
    </span>
  );
}
