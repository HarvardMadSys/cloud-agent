'use client';

import { Fragment, useLayoutEffect, useRef, useState, type ReactNode, type RefObject } from 'react';

import { clockTime, timeTitle } from '@/components/features/admin/dates';
import { ListHead } from '@/components/features/admin/list/ListHead';
import { Bone } from '@/components/ui/Bone';
import { Button } from '@/components/ui/Button';
import type { ChoiceItem } from '@/components/ui/choiceItems';
import { RefreshButton } from '@/components/ui/RefreshButton';
import { RetryNotice } from '@/components/ui/RetryNotice';
import { StatusText, type StatusTone } from '@/components/ui/StatusText';
import type { ProfilingControlRun, ProfilingControlSnapshot } from '@/lib/api/adminMeasurements';
import { useLiveClock } from '@/lib/liveClock';

import { FINE_PRINT, Notice } from '../console';
import type { ProfilingControlRead } from '../reads/measurements';
import { ServerName } from '../serverName';
import { useHostNames } from '../serverNames';
import { number } from '../shared';
import type { MeasurementView } from './measurementLink';
import { SERVER_SIDE_NOTE } from './present';
import { TurnOnDialog } from './TurnOnDialog';
import { useMeasurementControl } from './useMeasurementControl';
import { WriterLoss } from './WriterLoss';

export const TITLE = 'Measurements';

/** The tabs of the page's two views. */
export interface ViewTabs {
  label: string;
  items: readonly ChoiceItem<MeasurementView>[];
  current: MeasurementView;
  onChange: (view: MeasurementView) => void;
}

/** A name not listed here is shown verbatim: hiding it would describe a different run. */
const OPERATION_WORDS: Record<string, string> = {
  'attempt.startup': 'Sandbox startup',
  'terminal.open': 'Terminal opening',
  'files.list': 'File access',
  'files.open': 'File access',
};

/** Said beside the count it explains. */
const SAMPLE_NOTE =
  'A stored sample is one server-side record, and one terminal interaction can produce several.';

/** "On" states the configuration, and does not claim that samples are arriving. */
const STATUS: Record<string, string> = {
  off: 'Off',
  on: 'On',
  unmanaged: 'Set by deployment configuration',
};

function stopWords(reason: string | null): string | null {
  return !reason || reason === 'stopped' ? null : reason;
}

function sentence(text: string): string {
  const trimmed = text.trim();
  if (!trimmed) return '';
  const capital = `${trimmed.charAt(0).toUpperCase()}${trimmed.slice(1)}`;
  return /[.!?]$/.test(capital) ? capital : `${capital}.`;
}

function operationWords(operations: string[]): string {
  const words = new Set(operations.map((operation) => OPERATION_WORDS[operation] ?? operation));
  return words.size > 0 ? [...words].join(', ') : 'None selected';
}

function mmss(totalSeconds: number): string {
  const minutes = Math.floor(totalSeconds / 60);
  const seconds = totalSeconds % 60;
  return `${String(minutes).padStart(2, '0')}:${String(seconds).padStart(2, '0')}`;
}

/** Until the run ends, at `nowMs` on `performance.now()`. */
function secondsUntilEnd({ control, readAtMs }: ProfilingControlRead, nowMs: number) {
  if (control.run?.expires_at == null) return null;
  // The clock may last have ticked before the read, and 600 seconds must not then show as 601.
  const sinceReadMs = Math.max(0, nowMs - readAtMs);
  return Math.max(0, Math.ceil(control.run.seconds_remaining - sinceReadMs / 1000));
}

/** The run that is collecting now. */
const activeRun = ({ configured, status, run_active, run }: ProfilingControlSnapshot) =>
  configured && status === 'on' && run_active ? run : null;

/** The page's title with whether measurement is on, its switch, and what it collects. */
export function MeasurementsHead({
  tabs,
  refreshing,
  onRefresh,
  refreshKey,
  onDenied,
}: {
  tabs: ViewTabs;
  refreshing: boolean;
  onRefresh: () => void;
  refreshKey: number;
  onDenied: () => void;
}) {
  const measurement = useMeasurementControl(onDenied, refreshKey);
  const { snapshot, clear } = measurement;
  const control = snapshot?.control ?? null;
  const title = useRef<HTMLHeadingElement>(null);
  const [asking, setAsking] = useState(false);
  const ask = (open: boolean) => {
    clear();
    setAsking(open);
  };
  return (
    <div className="flex min-w-0 flex-col gap-3">
      <ListHead
        title={TITLE}
        titleRef={title}
        about={SERVER_SIDE_NOTE}
        tabs={tabs}
        actions={
          <>
            <State control={control} loading={measurement.loading} />
            <Switch measurement={measurement} onTurnOn={() => ask(true)} />
            <RefreshButton busy={refreshing} onClick={onRefresh} className="max-[480px]:ml-auto" />
          </>
        }
      />
      {/* Room is kept for the last or current run, which is read after the page is drawn. */}
      <p className="-mt-1.5 min-h-5 text-[13px] leading-5 text-secondary first-letter:uppercase max-sm:min-h-10 max-[359px]:min-h-[3.75rem]">
        {snapshot ? <Run read={snapshot} /> : null}
      </p>
      <Notices measurement={measurement} asking={asking} title={title} />
      <WriterLoss onDenied={onDenied} refreshKey={refreshKey} />
      {asking && control !== null && (
        <TurnOnDialog
          control={control}
          busy={Boolean(measurement.busy)}
          refused={measurement.refused}
          onEdit={clear}
          onClose={() => ask(false)}
          onDenied={onDenied}
          onTurnOn={async (choice) => {
            if (await measurement.turnOn(control, choice)) ask(false);
          }}
        />
      )}
    </div>
  );
}

type Measurement = ReturnType<typeof useMeasurementControl>;

/** None where the deployment's own configuration decides, or measurement cannot be had. */
function Switch({
  measurement: { snapshot, busy, turnOff },
  onTurnOn,
}: {
  measurement: Measurement;
  onTurnOn: () => void;
}) {
  if (!snapshot?.control.configured || !['off', 'on'].includes(snapshot.control.status))
    return null;
  const active = activeRun(snapshot.control);
  return (
    <Button busy={Boolean(busy)} onClick={active ? () => void turnOff(active) : onTurnOn}>
      {busy === 'disable' ? 'Turning off…' : active ? 'Turn off' : 'Turn on'}
    </Button>
  );
}

/** Why the state could not be read. The read that ends it moves its button’s focus to `title`. */
function Unread({
  detail,
  busy,
  onRetry,
  title,
}: {
  detail: string;
  busy: boolean;
  onRetry: () => void;
  title: RefObject<HTMLElement>;
}) {
  const notice = useRef<HTMLDivElement>(null);
  useLayoutEffect(() => {
    const [own, heading] = [notice.current, title.current];
    return () => {
      if (own?.contains(document.activeElement)) heading?.focus();
    };
  }, [title]);
  return (
    <div ref={notice}>
      <RetryNotice
        className="text-sm"
        message="Could not read whether measurement is on."
        detail={detail}
        label="Try again"
        busy={busy}
        onRetry={onRetry}
      />
    </div>
  );
}

/** What went wrong with the switch, and what a change of it still waits for. */
function Notices({
  measurement,
  asking,
  title,
}: {
  measurement: Measurement;
  asking: boolean;
  title: RefObject<HTMLElement>;
}) {
  const { snapshot, loading, error, stale, changed, refused, retry } = measurement;
  const control = snapshot?.control;
  return (
    <>
      {error !== null && <Unread detail={error} busy={loading} onRetry={retry} title={title} />}
      {stale && <Notice warning>Couldn’t refresh; showing the last successful read.</Notice>}
      {control?.status === 'unavailable' && (
        <p className={FINE_PRINT}>This deployment is not set up to switch it on here.</p>
      )}
      {changed && control?.sync_note ? (
        <p className={FINE_PRINT}>{sentence(control.sync_note)}</p>
      ) : null}
      {/* The dialog says why turning it on was refused. */}
      {!asking && <Notice error>{refused}</Notice>}
    </>
  );
}

function State({
  control,
  loading,
}: {
  control: ProfilingControlSnapshot | null;
  loading: boolean;
}) {
  if (control === null)
    return loading ? (
      <>
        <p role="status" className="sr-only">
          Reading whether measurement is on…
        </p>
        <Bone className="h-2.5 w-24" />
      </>
    ) : null;
  const off: StatusTone = control.status === 'off' ? 'neutral' : 'warning';
  return (
    <span className="mr-1 text-sm" title={sentence(control.sync_note) || undefined}>
      <StatusText tone={activeRun(control) ? 'success' : off}>
        {STATUS[control.status] ?? 'Unavailable'}
      </StatusText>
    </span>
  );
}

/** The run that is collecting, or the last one. */
function Run({ read }: { read: ProfilingControlRead }) {
  const { control } = read;
  const active = activeRun(control);
  if (active) return <RunFacts read={read} run={active} />;
  if (control.status !== 'off' || !control.last_stopped_run) return null;
  return <StoppedRun run={control.last_stopped_run} />;
}

function RunFacts({ read, run }: { read: ProfilingControlRead; run: ProfilingControlRun }) {
  const secondsLeft = useLiveClock((nowMs) => secondsUntilEnd(read, nowMs));
  const samples = read.control.stored_samples;
  const servers = useHostNames();
  const host = run.target?.host;
  const facts: ReactNode[] = [
    <span key="operations">{operationWords(run.operations)}</span>,
    host ? (
      <ServerName key="server" host={host} given={servers.get(host)} />
    ) : (
      <span key="server">All servers</span>
    ),
  ];
  if (run.started_at)
    facts.push(
      <span key="since" title={timeTitle(run.started_at)}>
        since {clockTime(run.started_at)}
      </span>,
    );
  facts.push(
    <span key="samples" className="cursor-help" title={SAMPLE_NOTE}>
      {number(samples)} sample{samples === 1 ? '' : 's'}
    </span>,
  );
  if (run.expires_at !== null)
    facts.push(
      <span key="expires" title={`Stops at ${timeTitle(run.expires_at)}`}>
        {secondsLeft === null ? 'stops at a set time' : `stops in ${mmss(secondsLeft)}`}
      </span>,
    );
  // Each separator is glued to the fact before it, so a narrow page wraps between facts.
  return facts.map((fact, at) => (
    <Fragment key={at}>
      {at > 0 && '\u00a0· '}
      {fact}
    </Fragment>
  ));
}

function StoppedRun({ run }: { run: ProfilingControlRun }) {
  const why = stopWords(run.stop_reason);
  return (
    <span title={run.run_id}>
      {run.stopped_at ? `last run stopped ${clockTime(run.stopped_at)}` : 'last run stopped'}
      {why ? ` (${why})` : ''}
    </span>
  );
}
