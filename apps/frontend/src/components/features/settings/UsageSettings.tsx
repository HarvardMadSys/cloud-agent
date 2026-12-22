'use client';

import Link from 'next/link';
import { useCallback, useEffect, useRef, useState } from 'react';
import { useLocale } from '@/components/providers';
import type { TranslationKey } from '@/lib/i18n/translate';
import {
  getOwnerContainers,
  type ContainerState,
  type OwnerContainer,
  type OwnerContainerList,
  type UsageRangePreset,
} from '@/lib/api/ownerUsage';
import { ContextInsights } from './ContextInsights';
import { UsageHistory } from './UsageHistory';
import {
  SettingsBadge,
  SettingsGroup,
  SettingsRow,
  SettingsSection,
  StatusText,
  type StatusTone,
} from './layout';
import {
  FOOTNOTE,
  LIST_ROW,
  LoadError,
  MORE_ROW,
  RangeSelect,
  StatStrip,
  Tile,
  errorKey,
  useFocusAdded,
} from './UsageParts';
import { STATE_ORDER, decimal, formatMemory, relativeTime } from './usagePresent';

/** Hosts sample every 15 seconds; reading faster shows nothing new. */
export const CONTAINER_REFRESH_MS = 15_000;
const PAGE = 50;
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
 * Your containers now, what your work used over a range, and how large each
 * conversation's context got over the same range. The range is chosen once,
 * beside the History label, which says that the insights read it too.
 */
export function UsageSettings() {
  const { t } = useLocale();
  const [range, setRange] = useState<UsageRangePreset>('7d');
  return (
    <>
      <Containers />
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
      />
      <ContextInsights range={range} />
    </>
  );
}

function Containers() {
  const { t, locale } = useLocale();
  const [list, setList] = useState<OwnerContainerList | null>(null);
  const [containers, setContainers] = useState<OwnerContainer[]>([]);
  const [cursor, setCursor] = useState<string | null>(null);
  const [error, setError] = useState<TranslationKey | null>(null);
  const [loadingMore, setLoadingMore] = useState(false);
  const [nowMs, setNowMs] = useState(() => Date.now());
  // Only the most recently sent read may land: a refresh sent before "Show
  // more" must not replace the longer list that followed it.
  const latest = useRef(0);
  const shown = useRef(PAGE);
  const rowList = useRef<HTMLUListElement>(null);
  const focusAdded = useFocusAdded(rowList);

  const refresh = useCallback(
    async ({ quiet = false }: { quiet?: boolean } = {}) => {
      const request = ++latest.current;
      try {
        const page = await getOwnerContainers({
          limit: Math.min(MAX_PAGE, Math.max(PAGE, shown.current)),
        });
        // One read returns at most MAX_PAGE rows. Past that, read on until
        // every row "Show more" added is read again, or the refresh shortens
        // the list.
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
        setContainers(rows);
        setCursor(next);
        setNowMs(Date.now());
        setError(null);
      } catch (cause) {
        if (request === latest.current && !quiet) {
          setError(errorKey(cause));
        }
      }
    },
    // Not `t`: a change of language re-renders the list from what it holds.
    // Reading it again sent a second request and restarted the refresh.
    [],
  );

  useEffect(() => {
    void refresh();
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
      const page = await getOwnerContainers({ cursor, limit: PAGE });
      if (request !== latest.current) return;
      setContainers((current) => {
        const next = [...current, ...page.containers];
        shown.current = next.length;
        return next;
      });
      setCursor(page.next_cursor);
      if (!page.next_cursor) focusAdded(page.containers[0]?.id ?? null);
    } catch (cause) {
      if (request === latest.current) setError(errorKey(cause));
    } finally {
      setLoadingMore(false);
    }
  }

  const title = t('settings.usage.containers');
  if (!list) {
    return (
      <SettingsSection id="settings-usage-containers" title={title}>
        <SettingsGroup>
          {error ? (
            <LoadError error={error} onRetry={() => void refresh()} />
          ) : (
            <div aria-label={t('settings.usage.loading')} className="bg-surface px-4 py-3.5">
              <div className="h-5 w-24 animate-pulse rounded bg-surface-hover motion-reduce:animate-none" />
              <div className="mt-1.5 h-6 w-16 animate-pulse rounded bg-surface-hover motion-reduce:animate-none" />
            </div>
          )}
        </SettingsGroup>
      </SettingsSection>
    );
  }

  const states = STATE_ORDER.filter((state) => (list.counts[state] ?? 0) > 0);
  const { current } = list;
  return (
    <SettingsSection id="settings-usage-containers" title={title}>
      <SettingsGroup>
        <StatStrip>
          <Tile
            label={t('settings.usage.total')}
            value={list.total_count.toLocaleString(locale)}
            detail={states
              .map((state) => t(STATE_COUNT[state], { count: list.counts[state] ?? 0 }))
              .join(' · ')}
          />
          <Tile
            label={t('settings.usage.cpuNow')}
            value={t('settings.usage.cores', { value: decimal(current.cpu_cores) })}
          />
          <Tile label={t('settings.usage.memoryNow')} value={formatMemory(current.memory_bytes)} />
        </StatStrip>
        {error ? <LoadError error={error} onRetry={() => void refresh()} /> : null}
        {containers.length === 0 ? (
          <SettingsRow description={t('settings.usage.empty')} />
        ) : (
          <ul ref={rowList} className="divide-y divide-border">
            {containers.map((container) => (
              <ContainerRow key={container.id} container={container} nowMs={nowMs} />
            ))}
          </ul>
        )}
        {cursor ? (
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
      {current.unmeasured > 0 ? (
        <p className={`mt-3 ${FOOTNOTE}`}>
          {t('settings.usage.unmeasured', { count: current.unmeasured })}
        </p>
      ) : null}
    </SettingsSection>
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
      <StatusText tone={TONE[container.state]} className="min-w-[5.75rem]">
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
      {first.archived ? <SettingsBadge>{t('settings.usage.archived')}</SettingsBadge> : null}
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
