'use client';

import Link from 'next/link';
import { useCallback, useEffect, useRef, useState } from 'react';
import { useLocale } from '@/components/providers';
import { useSignedInAccount } from '@/components/providers/AuthProvider';
import type { TranslationKey } from '@/lib/i18n/translate';
import {
  getOwnerContainers,
  type ContainerState,
  type OwnerContainer,
  type OwnerContainerList,
  type UsageRangePreset,
} from '@/lib/api/ownerUsage';
import { BelowRead } from '@/components/ui/BelowRead';
import { ContextInsights } from './ContextInsights';
import { UsageHistory } from './UsageHistory';
import { ContainersOutline } from './UsageOutlines';
import { SettingsGroup, SettingsRow, SettingsSection } from '@/components/features/settings/layout';
import {
  CONTAINERS_PAGE,
  FIRST_USAGE_RANGE,
  usageContainers,
  usageResources,
  usageTokens,
} from './usageReads';
import { Badge } from '@/components/ui/Badge';
import { StatusText, type StatusTone } from '@/components/ui/StatusText';
import {
  FOOTNOTE,
  LIST_ROW,
  LoadError,
  MORE_ROW,
  RangeSelect,
  errorKey,
  useFocusAdded,
} from './UsageParts';
import { Stat, StatStrip } from '@/components/ui/StatStrip';
import { STATE_ORDER, decimal, formatMemory, relativeTime } from './usagePresent';
import '@/lib/i18n/dictionaries/usage';
import '@/lib/i18n/dictionaries/context';

/** Hosts sample every 15 seconds; reading faster shows nothing new. */
export const CONTAINER_REFRESH_MS = 15_000;
const MAX_PAGE = 100;

const TONE: Record<ContainerState, StatusTone> = {
  running: 'success',
  starting: 'warning',
  stopping: 'warning',
  stopped: 'neutral',
  stored: 'neutral',
  deleting: 'neutral',
  unavailable: 'error',
};

const STATE_LABEL: Record<ContainerState, TranslationKey> = {
  running: 'settings.usage.state.running',
  starting: 'settings.usage.state.starting',
  stopping: 'settings.usage.state.stopping',
  stopped: 'settings.usage.state.stopped',
  stored: 'settings.usage.state.stored',
  deleting: 'settings.usage.state.deleting',
  unavailable: 'settings.usage.state.unavailable',
};

const STATE_COUNT: Record<ContainerState, TranslationKey> = {
  running: 'settings.usage.stateCount.running',
  starting: 'settings.usage.stateCount.starting',
  stopping: 'settings.usage.stateCount.stopping',
  stopped: 'settings.usage.stateCount.stopped',
  stored: 'settings.usage.stateCount.stored',
  deleting: 'settings.usage.stateCount.deleting',
  unavailable: 'settings.usage.stateCount.unavailable',
};

/**
 * Your containers now, then history and context insights over one shared range. All are read at
 * once; each is drawn when the lists above it have their length.
 */
export function UsageSections() {
  const { t } = useLocale();
  const account = useSignedInAccount();
  const [range, setRange] = useState<UsageRangePreset>(FIRST_USAGE_RANGE);
  const [containersRead, setContainersRead] = useState(
    () => usageContainers.last(account) !== null,
  );
  const [historyRead, setHistoryRead] = useState(
    () => (usageTokens.last(account, range) && usageResources.last(account, range)) !== null,
  );
  const onContainersRead = useCallback(() => setContainersRead(true), []);
  const onHistoryRead = useCallback(() => setHistoryRead(true), []);
  return (
    <>
      <Containers onRead={onContainersRead} />
      <BelowRead ready={containersRead}>
        <UsageHistory
          range={range}
          description={<span id="settings-usage-range-note">{t('usage.range.scopeNote')}</span>}
          action={
            <div
              role="group"
              aria-label={t('usage.range.scope')}
              aria-describedby="settings-usage-range-note"
            >
              <RangeSelect id="settings-usage-range" value={range} onChange={setRange} />
            </div>
          }
          onRead={onHistoryRead}
        />
      </BelowRead>
      <BelowRead ready={containersRead && historyRead}>
        <ContextInsights range={range} />
      </BelowRead>
    </>
  );
}

/** The containers listed so far, and where the next page starts. */
type Rows = Pick<OwnerContainerList, 'containers' | 'next_cursor'>;
const rowsOf = (list: Rows | null): Rows => list ?? { containers: [], next_cursor: null };

/** The first `count` containers. As many as the page opens with are kept for the next visit. */
function readContainers(account: string | undefined, count: number, opening: boolean) {
  if (opening) return usageContainers.read(account);
  if (count <= CONTAINERS_PAGE) return usageContainers.reread(account);
  return getOwnerContainers({ limit: Math.min(MAX_PAGE, count) });
}

/** `onRead` is called once the first read has answered or failed. */
function Containers({ onRead }: { onRead: () => void }) {
  const { t } = useLocale();
  const account = useSignedInAccount();
  const [list, setList] = useState<OwnerContainerList | null>(() => usageContainers.last(account));
  const [{ containers, next_cursor: cursor }, setRows] = useState(() => rowsOf(list));
  const [error, setError] = useState<TranslationKey | null>(null);
  const [loadingMore, setLoadingMore] = useState(false);
  const [nowMs, setNowMs] = useState(() => Date.now());
  // Only the latest read may land: a refresh sent before "Show more" must not replace the longer
  // list that followed it.
  const latest = useRef(0);
  const shown = useRef(CONTAINERS_PAGE);
  const rowList = useRef<HTMLUListElement>(null);
  const focusAdded = useFocusAdded(rowList);

  const refresh = useCallback(
    async ({ quiet = false, opening = false }: { quiet?: boolean; opening?: boolean } = {}) => {
      const request = ++latest.current;
      try {
        const page = await readContainers(account, shown.current, opening);
        // Past MAX_PAGE rows, read on until every row "Show more" added is read again, or the
        // refresh shortens the list.
        let rows = page.containers;
        let next = page.next_cursor;
        while (
          next &&
          shown.current > MAX_PAGE &&
          rows.length < shown.current &&
          request === latest.current
        ) {
          const more = await getOwnerContainers({
            cursor: next,
            limit: Math.min(MAX_PAGE, shown.current - rows.length),
          });
          rows = [...rows, ...more.containers];
          next = more.next_cursor;
        }
        if (request !== latest.current) return;
        setList(page);
        setRows({ containers: rows, next_cursor: next });
        setNowMs(Date.now());
        setError(null);
      } catch (cause) {
        if (request === latest.current && !quiet) {
          setError(errorKey(cause));
        }
      }
    },
    [account],
  );

  useEffect(() => {
    void refresh({ opening: true });
    const timer = window.setInterval(() => {
      if (document.visibilityState === 'visible') void refresh({ quiet: true });
    }, CONTAINER_REFRESH_MS);
    return () => window.clearInterval(timer);
  }, [refresh]);

  async function showMore() {
    if (!cursor || loadingMore) return;
    setLoadingMore(true);
    const request = ++latest.current;
    try {
      const page = await getOwnerContainers({ cursor, limit: CONTAINERS_PAGE });
      if (request !== latest.current) return;
      setRows((current) => {
        const next = [...current.containers, ...page.containers];
        shown.current = next.length;
        return { containers: next, next_cursor: page.next_cursor };
      });
      if (!page.next_cursor) focusAdded(page.containers[0]?.id ?? null);
    } catch (cause) {
      if (request === latest.current) setError(errorKey(cause));
    } finally {
      setLoadingMore(false);
    }
  }

  const read = list !== null || error !== null;
  useEffect(() => {
    if (read) onRead();
  }, [read, onRead]);

  const unmeasured = list?.current.unmeasured ?? 0;
  return (
    <SettingsSection id="settings-usage-containers" title={t('settings.usage.containers')}>
      {read ? null : (
        <p role="status" className="sr-only">
          {t('settings.usage.loading')}
        </p>
      )}
      <SettingsGroup>
        {list || !error ? <ContainerTiles list={list} /> : null}
        {error ? <LoadError error={error} onRetry={() => void refresh()} /> : null}
        {read ? null : <ContainersOutline />}
        {list && containers.length === 0 ? (
          <SettingsRow description={t('settings.usage.empty')} />
        ) : null}
        {containers.length > 0 ? (
          <ul ref={rowList} className="divide-y divide-border">
            {containers.map((container) => (
              <ContainerRow key={container.id} container={container} nowMs={nowMs} />
            ))}
          </ul>
        ) : null}
        {list && cursor ? (
          <button
            type="button"
            onClick={() => void showMore()}
            aria-disabled={loadingMore}
            className={MORE_ROW}
          >
            {t(loadingMore ? 'settings.usage.loadingMore' : 'settings.usage.showMore', {
              count: list.total_count - containers.length,
            })}
          </button>
        ) : null}
      </SettingsGroup>
      {unmeasured > 0 ? (
        <p className={`mt-3 ${FOOTNOTE}`}>
          {t('settings.usage.unmeasured', { count: unmeasured })}
        </p>
      ) : null}
    </SettingsSection>
  );
}

/** The totals; dashes in the same places until they are read. */
function ContainerTiles({ list }: { list: OwnerContainerList | null }) {
  const { t, locale } = useLocale();
  if (!list) {
    return (
      <StatStrip framed busy>
        {/* An account with containers has a line of states under their number. */}
        <Stat label={t('settings.usage.total')} value="—" note={'\u00a0'} />
        <Stat label={t('settings.usage.cpuNow')} value="—" />
        <Stat label={t('settings.usage.memoryNow')} value="—" />
      </StatStrip>
    );
  }
  const { counts, current } = list;
  const states = STATE_ORDER.filter((state) => (counts[state] ?? 0) > 0);
  const [memoryNow, memoryUnit] = formatMemory(current.memory_bytes).split(' ');
  return (
    <StatStrip framed busy={false}>
      <Stat
        label={t('settings.usage.total')}
        value={list.total_count.toLocaleString(locale)}
        note={states
          .map((state) => t(STATE_COUNT[state], { count: counts[state] ?? 0 }))
          .join(' · ')}
      />
      <Stat
        label={t('settings.usage.cpuNow')}
        value={decimal(current.cpu_cores)}
        unit={t('settings.usage.cores')}
      />
      <Stat label={t('settings.usage.memoryNow')} value={memoryNow} unit={memoryUnit} />
    </StatStrip>
  );
}

function ContainerRow({ container, nowMs }: { container: OwnerContainer; nowMs: number }) {
  const { t } = useLocale();
  return (
    <li
      tabIndex={-1}
      data-row={container.id}
      className={`flex flex-wrap items-center gap-x-4 gap-y-1.5 ${LIST_ROW}`}
    >
      <div className="min-w-0 flex-[1_1_14rem] space-y-0.5">
        <ContainerChats container={container} />
        <ContainerPlace container={container} nowMs={nowMs} />
      </div>
      <ContainerFigures container={container} />
      <StatusText tone={TONE[container.state]} className="min-w-[5.75rem] text-[13px] leading-5">
        {t(STATE_LABEL[container.state])}
      </StatusText>
    </li>
  );
}

/** The container's first chat, as a link when it can be opened, and how many more share it. */
function ContainerChats({ container }: { container: OwnerContainer }) {
  const { t } = useLocale();
  const [first, ...rest] = container.chats;
  if (!first) return null;
  const more = container.chat_count - 1;
  const name = (chat: { title: string | null }) => chat.title || t('settings.usage.untitled');
  const titleClass = 'min-w-0 truncate text-sm leading-5 text-foreground';
  return (
    <div className="flex min-w-0 flex-wrap items-center gap-x-2 gap-y-1">
      {first.job_id ? (
        <Link
          href={`/${encodeURIComponent(first.job_id)}`}
          className={`ui-focus-ring rounded hover:underline ${titleClass}`}
        >
          {name(first)}
        </Link>
      ) : (
        <span className={titleClass}>{name(first)}</span>
      )}
      {first.archived ? <Badge>{t('settings.usage.archived')}</Badge> : null}
      {more > 0 ? (
        <span className="text-[13px] leading-5 text-muted" title={rest.map(name).join('\n')}>
          {t('settings.usage.moreChats', { count: more })}
        </span>
      ) : null}
    </div>
  );
}

/** The repository, and when a running container stops or a stopped one was last used. */
function ContainerPlace({ container, nowMs }: { container: OwnerContainer; nowMs: number }) {
  const { t, locale } = useLocale();
  let when: string | null = null;
  if (container.state !== 'running') {
    when = t('settings.usage.lastUsed', {
      when: relativeTime(container.last_activity_at, nowMs, locale),
    });
  } else if (container.idle_deadline) {
    when = t('settings.usage.idleStop', {
      when: relativeTime(container.idle_deadline, nowMs, locale),
    });
  }
  if (!container.repo && !when) return null;
  return (
    <p className="flex min-w-0 flex-wrap gap-x-1.5 text-[13px] leading-5 text-secondary">
      {container.repo ? <span className="min-w-0 truncate">{container.repo}</span> : null}
      {container.repo && when ? <span aria-hidden="true">·</span> : null}
      {when ? <span>{when}</span> : null}
    </p>
  );
}

/** A running container's CPU and memory against its limits; otherwise the limits alone. */
function ContainerFigures({ container }: { container: OwnerContainer }) {
  const { t } = useLocale();
  const running = container.state === 'running';
  const cpuLimit = container.cpu_limit_cores === null ? '—' : decimal(container.cpu_limit_cores);
  const memoryLimit = formatMemory(container.memory_limit_bytes);
  const reading = container.reading && !container.reading.stale ? container.reading : null;
  let text = t('settings.usage.limits', { cpu: cpuLimit, memory: memoryLimit });
  if (running && reading) {
    text = t('settings.usage.reading', {
      cpu: reading.cpu_cores === null ? '—' : decimal(reading.cpu_cores),
      cpuLimit,
      memory: formatMemory(reading.memory_bytes),
      memoryLimit,
    });
  } else if (running) {
    text = t('settings.usage.noReading');
  }
  return (
    <p
      className={`text-[13px] leading-5 tabular-nums ${running ? 'text-foreground/80' : 'text-muted'}`}
    >
      {text}
    </p>
  );
}
