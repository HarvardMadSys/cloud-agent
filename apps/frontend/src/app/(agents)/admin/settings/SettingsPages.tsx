'use client';

import Link from 'next/link';
import { usePathname } from 'next/navigation';
import {
  useCallback,
  useEffect,
  useRef,
  useState,
  type MouseEvent,
  type ReactNode,
  type RefObject,
} from 'react';

import { ValueEditing } from '@/components/features/admin/values/ValueEditing';
import { rolloutInWords } from '@/components/features/admin/values/words';
import { About } from '@/components/ui/About';
import { Bone } from '@/components/ui/Bone';
import { BelowRead } from '@/components/ui/BelowRead';
import { BackLink } from '@/components/ui/BackLink';
import { useEscape } from '@/components/ui/escapeLayers';
import { PageHeader } from '@/components/ui/PageHeader';
import { PartWaiting } from '@/components/ui/PartWaiting';
import { RefreshButton } from '@/components/ui/RefreshButton';
import { RetryNotice } from '@/components/ui/RetryNotice';
import { SearchField } from '@/components/ui/SearchField';
import { onDemand, useLoadWhen } from '@/lib/onDemand';
import { APIError } from '@/lib/utils/errors';

import { AtFoot } from '../AdminNoticePlace';
import { AdminPage } from '../AdminPage';
import { useSettingsRevision } from '../adminReads';
import { DETAIL_LINK, HEAD_LINK } from '../console';
import { Outlined } from '../outlines';
import { ReadNotice } from '../ReadNotice';
import { useBackToAddServer } from '../servers/add/fromAddServer';
import { AdminRequired, dateTime } from '../shared';
import { AllSettings, Summary } from './AllSettings';
import { rollout, rolloutOf, type ServerChoices, type Subject } from './catalogue';
import type { ComputeSettingsProps } from './ComputeSettings';
import { GitHubAddressConsequence } from './GitHubAddressImpact';
import { GitHubAppRow } from './GitHubAppRow';
import { IssuerConsequence } from './IssuerChangeImpact';
import { ListChips } from './ListChips';
import { SettingHistoryProvider } from './SettingHistoryProvider';
import { found, foundInWords, SettingResults } from './SettingResults';
import type { Found } from './searchSettings';
import { IN_ONE_FORM, type Addressed } from './settingsInForms';
import { setupLeft, type SetupLeft } from './setupLeft';
import { provideSettingsMove } from './moveInSettings';
import { missingIn } from './SetupRequired';
import { SubjectGroups, SubjectOutline, type GroupParts } from './SubjectGroups';
import {
  EXPECTED_SUBJECTS,
  SETTINGS,
  subjectAt,
  subjectHref,
  subjectOfComputeSection,
} from './subjects';
import { useTests } from './TestButtons';
import { useConfiguration, type ConfigurationState } from './useConfiguration';
import { provideValuesOnScreen } from './valuesOnScreen';
import { useFindShortcut, useSearch } from './useSearch';
import { useServerChoices } from './useServerChoices';

/** The forms of the servers and of auto-scaling. No other subject needs their code. */
const ComputeSettings = onDemand<ComputeSettingsProps>(
  async () => (await import('./ComputeSettings')).default,
  ({ subject }, waiting) => (subject ? <PartWaiting {...waiting} /> : null),
);

/** It has the names of accounts with it, and stands in the info icon of one group. */
const LastSaved = onDemand(
  async () => (await import('./LastSaved')).LastSaved,
  (_props, { failed }) => <p>{failed ? 'Could not read when it was saved last.' : 'Loading…'}</p>,
);

const COUNTS = { provider_links: IssuerConsequence, github_tokens: GitHubAddressConsequence };

type Listed = (typeof EXPECTED_SUBJECTS)[number];

/** The subject of a setting that is still looked for. */
const LOOKED_FOR: Listed = { key: '', title: '', section: '' };

/** Where the things are that the settings of a subject are about. */
const RELATED: Record<string, { href: string; label: string }> = {
  'sign-in': { href: '/admin/users', label: 'See all users' },
  models: { href: '/admin/models', label: 'See provided models' },
  sandboxes: { href: '/admin/sandboxes', label: 'See all sandboxes' },
  servers: { href: '/admin/servers', label: 'See all servers' },
  'auto-scaling': { href: '/admin/servers', label: 'See all servers' },
  security: { href: '/admin/security', label: 'See security checks' },
};

const isPlain = (event: MouseEvent) =>
  event.button === 0 && !event.metaKey && !event.ctrlKey && !event.shiftKey && !event.altKey;

/** Whether an address has a setting and not its subject, which the settings say once read. */
const isOfSetting = ({ pathname, hash }: { pathname: string; hash: string }) =>
  subjectAt(pathname) === null && hash.length > 1;

/**
 * Moves between the subjects without a request: all of them are drawn from one answer, and what is
 * not saved stays. Each has its address all the same.
 */
function useSubjectAddress() {
  const subject = subjectAt(usePathname() ?? '') ?? null;
  /** Counts the links followed, since one to the same address leads to its setting again. */
  const [visits, setVisits] = useState(0);
  /** While the subject of the setting in the address is not known. */
  const [looking, setLooking] = useState(() => isOfSetting(window.location));
  if (looking && subject !== null) setLooking(false);
  /** Set while the address is being answered: Back would otherwise return to it, and be sent on. */
  const replaces = useRef(false);
  /** Set while the console's search leads to a page, whose heading then takes the focus. */
  const searched = useRef(false);
  const go = useCallback((href: string) => {
    const to = new URL(href, window.location.href);
    // The way back to Add server stays on every page of the settings.
    const from = new URLSearchParams(window.location.search).get('from');
    if (from) to.searchParams.set('from', from);
    const { pathname, search, hash } = to;
    if (replaces.current) {
      window.history.replaceState(null, '', `${pathname}${search}${window.location.hash}`);
      return;
    }
    const address = `${pathname}${search}${hash}`;
    const now = window.location;
    if (address !== `${now.pathname}${now.search}${now.hash}`) {
      window.history.pushState(null, '', address);
    }
    if (!hash) document.getElementById('agents-workspace')?.scrollTo?.({ top: 0 });
    setVisits((count) => count + 1);
    setLooking(isOfSetting(to));
  }, []);
  useEffect(
    () =>
      provideSettingsMove((href) => {
        searched.current = !new URL(href, window.location.href).hash;
        go(href);
      }),
    [go],
  );
  const follow = (event: MouseEvent) => {
    const link = (event.target as Element).closest?.('a[href]');
    if (!(link instanceof HTMLAnchorElement) || link.target || !isPlain(event)) return;
    if (link.origin !== window.location.origin || subjectAt(link.pathname) === undefined) return;
    event.preventDefault();
    event.stopPropagation();
    go(link.href);
  };
  return { subject, visits, looking, setLooking, go, replaces, searched, follow };
}

/**
 * The heading of the page on screen. It takes the focus once a link has led there, unless the link
 * is still on screen or the address names something on the page. The console's search would give
 * the focus back to where it was opened, such as Find a setting.
 */
function useHeadingFocus(
  { subject, visits, searched }: ReturnType<typeof useSubjectAddress>,
  finding: boolean,
) {
  const heading = useRef<HTMLHeadingElement>(null);
  const shown = useRef({ subject, visits });
  useEffect(() => {
    // The page that the link led to is drawn after this one.
    if (finding || subject !== (subjectAt(window.location.pathname) ?? null)) return;
    const before = shown.current;
    if (before.subject === subject && before.visits === visits) return;
    shown.current = { subject, visits };
    const lost = document.activeElement === document.body;
    if (lost || searched.current) heading.current?.focus({ preventScroll: true });
    searched.current = false;
  }, [subject, visits, searched, finding]);
  return heading;
}

/** Brings the element `id` on screen, with the focus, once its list has been read and drawn. */
function bringOnceDrawn(id: string): () => void {
  const bring = () => {
    const element = document.getElementById(id);
    if (!element?.getClientRects().length) return false;
    element.scrollIntoView?.({ block: 'start' });
    const named = element.querySelector<HTMLElement>('h2, h3') ?? element;
    if (named.tabIndex < 0) named.tabIndex = -1;
    named.focus({ preventScroll: true });
    return true;
  };
  if (bring()) return () => {};
  const observer = new MutationObserver(() => {
    if (bring()) observer.disconnect();
  });
  observer.observe(document.body, { childList: true, subtree: true, attributeFilter: ['hidden'] });
  return () => observer.disconnect();
}

/** What stood before a setting's key in the addresses that the former pages gave. */
const FORMER_IDS = /^(application|host|archive)-setting-/;
const FORMER_KEYS: Record<string, string> = {
  'archive-setting-checkpoints': 'checkpoints_enabled',
  'archive-setting-s3_uri': 'bucket',
};

/**
 * Brings the setting in the address on screen, an address from before the subjects included. It
 * answers with it for the settings that have a form of their own.
 */
function useAddressedSetting(
  { subject, visits, setLooking, replaces }: ReturnType<typeof useSubjectAddress>,
  { configuration, reveal }: ConfigurationState,
) {
  const latest = useRef(reveal);
  latest.current = reveal;
  const ready = configuration !== null;
  const [addressed, setAddressed] = useState<Addressed | null>(null);
  // What a redirect from one of the former tabs left in the address.
  useEffect(() => {
    const url = new URL(window.location.href);
    if (!url.searchParams.has('tab')) return;
    url.searchParams.delete('tab');
    window.history.replaceState(null, '', `${url.pathname}${url.search}${url.hash}`);
  }, []);
  useEffect(() => {
    if (!ready) return undefined;
    const show = () => {
      let name: string;
      try {
        name = decodeURIComponent(window.location.hash.slice(1));
      } catch {
        return;
      }
      const at = subjectAt(window.location.pathname);
      setAddressed(at && name ? { subject: at, key: name } : null);
      if (!name) return;
      const compute = subjectOfComputeSection(name);
      if (compute) {
        if (compute !== at) {
          const { search, hash } = window.location;
          window.history.replaceState(null, '', `${subjectHref(compute)}${search}${hash}`);
        }
        stopLooking = bringOnceDrawn(name);
      } else if (at !== IN_ONE_FORM) {
        replaces.current = true;
        latest.current(FORMER_KEYS[name] ?? name.replace(FORMER_IDS, ''), at);
        replaces.current = false;
      }
    };
    let stopLooking = () => {};
    const again = () => {
      stopLooking();
      show();
      // No setting has that name.
      if (isOfSetting(window.location)) setLooking(false);
    };
    again();
    window.addEventListener('hashchange', again);
    return () => {
      stopLooking();
      window.removeEventListener('hashchange', again);
    };
  }, [ready, visits, setLooking, replaces]);
  // Not before its subject is on screen, since nothing else can take the focus.
  return addressed?.subject === subject ? addressed : null;
}

const railLook = (current: boolean) =>
  `ui-focus-ring flex min-h-8 items-center rounded-lg px-2.5 transition-colors [@media(pointer:coarse)]:min-h-11 ${
    current
      ? 'bg-surface-hover font-medium text-foreground'
      : 'text-secondary hover:bg-surface-hover/70 hover:text-foreground'
  }`;

/** The subjects under their headings, each with what is not saved in it. */
function Rail({
  subjects,
  current,
  unsaved,
}: {
  subjects: readonly Listed[];
  /** Null on the page of all of them, undefined among results, which are of any. */
  current: string | null | undefined;
  unsaved: ReadonlyMap<string, number>;
}) {
  return (
    <nav
      aria-label="Settings"
      className="sticky top-5 max-h-[100dvh] text-[13.5px] max-[899px]:hidden"
    >
      <Link
        href={SETTINGS}
        prefetch={false}
        aria-current={current === null ? 'page' : undefined}
        className={railLook(current === null)}
      >
        All settings
      </Link>
      {subjects.map(({ key, title, section }, index) => {
        const count = unsaved.get(title);
        return (
          <div key={key}>
            {section === subjects[index - 1]?.section ? null : (
              <p className="mt-3.5 flex min-h-[26px] items-center px-2.5 text-xs font-medium text-secondary">
                {section}
              </p>
            )}
            <Link
              href={subjectHref(key)}
              prefetch={false}
              aria-current={key === current ? 'page' : undefined}
              className={railLook(key === current)}
            >
              {title}
              {count ? (
                <>
                  <span
                    aria-hidden="true"
                    className="ml-auto min-w-[18px] rounded-full bg-status-info-tint px-[5px] text-center text-xs font-semibold leading-4 text-status-info"
                  >
                    {count}
                  </span>
                  <span className="sr-only">, {count} not saved</span>
                </>
              ) : null}
            </Link>
          </div>
        );
      })}
    </nav>
  );
}

/** How many servers use the values of a subject, while some do not yet. */
function Rollout({ online, notYet }: { online: number; notYet: string[] }) {
  if (!notYet.length || !online) return null;
  const using = Math.max(0, online - notYet.length);
  return (
    <span className="flex items-center gap-2 text-xs text-secondary">
      <span aria-hidden="true" className="h-1 w-12 overflow-hidden rounded-full bg-surface-muted">
        <span
          className="block h-full rounded-full bg-status-info-mark transition-[width]"
          style={{ width: `${(using / online) * 100}%` }}
        />
      </span>
      <span role="status">
        {using} of {online} servers use these values
      </span>
      <About name="Servers without these values">Not yet: {notYet.join(', ')}</About>
    </span>
  );
}

function SubjectHead({
  subject,
  heading,
  children,
}: {
  subject: Listed;
  heading: RefObject<HTMLHeadingElement>;
  children?: ReactNode;
}) {
  const related = RELATED[subject.key];
  return (
    <div className="mb-8 flex min-h-8 flex-wrap items-center gap-x-3 gap-y-1">
      <h2
        ref={heading}
        tabIndex={-1}
        className="text-lg font-semibold leading-6 tracking-[-0.012em] focus:outline-none max-[899px]:text-[1.75rem] max-[899px]:leading-9 max-[899px]:tracking-[-0.024em]"
      >
        {subject.title ? (
          <>
            {subject.title}
            <span className="min-[900px]:hidden"> settings</span>
          </>
        ) : (
          <Bone className="inline-block h-5 w-40 align-middle" />
        )}
      </h2>
      {children}
      {related ? (
        <Link href={related.href} className={`ml-auto ${HEAD_LINK}`}>
          {related.label}
        </Link>
      ) : null}
    </div>
  );
}

function StaleNotice({ failed, readAt, reading, retry }: ConfigurationState) {
  return (
    <AtFoot>
      <RetryNotice
        tone="warning"
        className="pointer-events-auto mt-2 rounded-[10px] border border-border bg-surface-raised px-4 py-2 text-sm shadow-card"
        message={`Could not refresh. Showing ${dateTime(new Date(readAt).toISOString(), { form: 'time' })}.`}
        detail={failed}
        label="Try again"
        busy={reading}
        onRetry={() => void retry()}
      />
    </AtFoot>
  );
}

/** The groups of one subject, with what stands beside some of them. */
function SubjectBody({
  subject,
  settings,
  servers,
}: {
  subject: Subject;
  settings: ConfigurationState;
  servers: ServerChoices;
}) {
  const { configuration, editor } = settings;
  const setup = configuration?.setup;
  const tests = useTests((group) =>
    editor.unsaved.some(({ field }) => field.path.join('/') === `${subject.title}/${group}`),
  );
  useLoadWhen(subject.key === 'sandboxes', LastSaved);
  const archive = configuration?.documents['sandbox-archive'];
  const reached = rolloutOf(archive?.servers, servers);
  const archives = (
    <>
      {reached ? <p>In use on {rolloutInWords(reached)}.</p> : null}
      <LastSaved document="sandbox-archive" revision={archive?.revision ?? 0} />
    </>
  );
  const ownValues = (
    <p>
      Every server uses these. To give one server its own value, open it under{' '}
      <Link href="/admin/servers" className={DETAIL_LINK}>
        Servers
      </Link>
      .
    </p>
  );
  const parts: Record<string, GroupParts> = {
    messages: { Email: tests.Email },
    alerts: { Alerts: tests.Alerts },
    sandboxes: { Size: { about: ownValues }, Archives: { about: archives } },
    integrations: {
      GitHub: {
        before: (
          <GitHubAppRow
            textOf={(key) =>
              String(configuration?.documents.application?.settings[key]?.value ?? '').trim()
            }
            missing={
              setup?.groups.find(({ key }) => key === 'github')?.missing.map((one) => one.label) ??
              []
            }
          />
        ),
      },
    },
  };
  return (
    <SubjectGroups
      key={subject.key}
      subject={subject}
      settings={settings}
      missing={missingIn(setup)}
      address={`${window.location.origin}${subjectHref(subject.key)}`}
      parts={parts[subject.key]}
    />
  );
}

/** Everything of the subject on screen. Forms that are saved another way stay mounted. */
function SubjectContent({
  current,
  addressed,
  listed,
  settings,
  servers,
  heading,
  onDenied,
}: {
  current: string | null;
  addressed: Addressed | null;
  listed: Listed | undefined;
  settings: ConfigurationState;
  servers: ServerChoices;
  heading: RefObject<HTMLHeadingElement>;
  onDenied: (cause: unknown) => void;
}) {
  const { configuration, catalogue, failed } = settings;
  const subject = catalogue.subjects.find(({ key }) => key === current);
  return (
    <>
      {listed ? (
        <SubjectHead subject={listed} heading={heading}>
          {subject && configuration ? (
            <Rollout {...rollout(configuration, subject, servers)} />
          ) : null}
        </SubjectHead>
      ) : null}
      {current && configuration && !subject ? <NoSubject /> : null}
      {listed && (configuration || !failed) ? (
        <Outlined
          name="admin:settings"
          loading={!subject}
          label="Loading settings…"
          outline={<SubjectOutline />}
        >
          {subject ? <SubjectBody subject={subject} settings={settings} servers={servers} /> : null}
        </Outlined>
      ) : null}
      <BelowRead ready={configuration !== null || failed !== null}>
        <div className={subject?.groups.length ? 'mt-9' : undefined}>
          <ComputeSettings
            subject={current === 'servers' || current === 'auto-scaling' ? current : null}
            addressed={addressed}
            onAccessDenied={onDenied}
          />
        </div>
      </BelowRead>
    </>
  );
}

function NoSubject() {
  return (
    <p className="text-sm text-secondary">
      There are no settings at this address.{' '}
      <Link href={SETTINGS} prefetch={false} className={DETAIL_LINK}>
        All settings
      </Link>
    </p>
  );
}

/** Whether the editor is on the page at `pathname` too. */
const isSettings = (pathname: string) => subjectAt(pathname) !== undefined;

export function SettingsPages() {
  /** The names of what was not saved, once the access is gone. */
  const [denied, setDenied] = useState<string[] | null>(null);
  if (denied) {
    const lost = denied.length ? ` Your changes were not saved: ${denied.join(', ')}.` : '';
    return <AdminRequired message={`You no longer have administrator access.${lost}`} />;
  }
  return <SettingsView onDenied={setDenied} />;
}

/** Calls `onDenied` with the names of what is not saved, for a request that was refused. */
function useDenied(onDenied: (unsaved: string[]) => void) {
  const unsaved = useRef<string[]>([]);
  const denied = useCallback(
    (cause: unknown) => {
      // After a session that ended, the app goes to the sign-in page by itself.
      if (cause instanceof APIError && cause.statusCode === 401) return;
      onDenied(unsaved.current);
    },
    [onDenied],
  );
  return { unsaved, denied };
}

/** The way back, the title and the field that finds a setting. */
function SettingsHead({
  subject,
  own,
  heading,
  search,
  field,
  found: said,
  reading,
  onRefresh,
}: {
  subject: string | null;
  /** One subject is on screen, or will be. */
  own: boolean;
  heading: RefObject<HTMLHeadingElement>;
  search: ReturnType<typeof useSearch>;
  field: RefObject<HTMLInputElement>;
  /** What a screen reader hears of the results. */
  found: string;
  reading: boolean;
  onRefresh: () => void;
}) {
  const refresh = <RefreshButton label="Refresh settings" busy={reading} onClick={onRefresh} />;
  const back = useBackToAddServer();
  return (
    <>
      {own ? (
        <div className="flex items-center justify-between min-[900px]:hidden">
          <BackLink href={back?.href ?? SETTINGS}>{back?.label ?? 'Settings'}</BackLink>
          {refresh}
        </div>
      ) : null}
      {/* On a phone the subject's own heading is the title that shows. */}
      <div
        className={`max-w-[968px] ${own ? 'max-[899px]:sr-only max-[899px]:[&_[data-head-actions]]:hidden' : ''}`}
      >
        <PageHeader
          back={
            back ? (
              <span className={own ? 'max-[899px]:hidden' : undefined}>
                <BackLink href={back.href}>{back.label}</BackLink>
              </span>
            ) : undefined
          }
          title="Settings"
          titleRef={subject === null ? heading : undefined}
          actions={
            <div data-head-actions="" className="flex items-center gap-1 max-[480px]:w-full">
              <SearchField
                ref={field}
                label="Find a setting"
                value={search.query}
                onChange={search.setQuery}
                aria-keyshortcuts="/"
                autoComplete="off"
                spellCheck={false}
                className="w-80 max-[1179px]:w-[17rem] max-[480px]:w-auto max-[480px]:min-w-0 max-[480px]:flex-1"
              />
              {refresh}
            </div>
          }
        />
        <p role="status" className="sr-only">
          {said}
        </p>
      </div>
    </>
  );
}

function Unread({ failed, retry }: ConfigurationState) {
  return (
    <ReadNotice
      error={failed && `Could not read the settings: ${failed}`}
      onRetry={() => void retry()}
    />
  );
}

/** What is not saved, by the title of its subject. */
function unsavedIn({ editor }: ConfigurationState): ReadonlyMap<string, number> {
  const counts = new Map<string, number>();
  for (const { field } of editor.unsaved) {
    counts.set(field.path[0], (counts.get(field.path[0]) ?? 0) + 1);
  }
  return counts;
}

/** All settings, or the settings that a search or a chip leaves. Nothing on a subject's page. */
function Overview({
  search,
  hits,
  subjects,
  settings,
  servers,
  left,
  onShowAll,
}: {
  search: ReturnType<typeof useSearch>;
  hits: Found[] | null;
  subjects: readonly Listed[];
  settings: ConfigurationState;
  servers: ServerChoices;
  left: SetupLeft | null;
  onShowAll: () => void;
}) {
  const chips = search.only !== null || !search.searching;
  return (
    <>
      {chips ? (
        <ListChips only={search.only} settings={settings} left={left} onOnly={search.showOnly} />
      ) : null}
      {search.searching ? (
        <SettingResults
          search={search}
          hits={hits}
          left={left}
          settings={settings}
          missing={missingIn(settings.configuration?.setup)}
          onShowAll={onShowAll}
        />
      ) : (
        <AllSettings subjects={subjects} settings={settings} servers={servers} left={left} />
      )}
      {/* The chips keep a place for it. */}
      {chips || settings.configuration ? null : <Unread {...settings} />}
    </>
  );
}

/** Whether one subject is on screen, or will be, and which of `subjects` that is. */
function shownOf(
  subjects: readonly Listed[],
  { subject, looking }: ReturnType<typeof useSubjectAddress>,
  searching: boolean,
  failed: boolean,
): { own: boolean; listed?: Listed } {
  if (searching || (subject === null && (!looking || failed))) return { own: false };
  const listed = subject === null ? LOOKED_FOR : subjects.find(({ key }) => key === subject);
  return { own: true, listed };
}

/** Unmounted once a read or a save says that admin access is gone, which stops every poll. */
function SettingsView({ onDenied }: { onDenied: (unsaved: string[]) => void }) {
  const servers = useServerChoices();
  const address = useSubjectAddress();
  const { subject: current, go, follow } = address;
  const search = useSearch(current, address.visits, go);
  const { unsaved, denied } = useDenied(onDenied);
  const settings = useConfiguration({
    servers,
    onDenied: denied,
    onSubject: ({ key }) => {
      search.clear();
      if (key !== subjectAt(window.location.pathname)) go(subjectHref(key));
    },
  });
  const addressed = useAddressedSetting(address, settings);
  const heading = useHeadingFocus(address, search.searching);
  const { configuration, catalogue, editor, failed } = settings;
  unsaved.current = [...editor.unsaved, ...editor.leftOut].map(({ field }) => field.label);
  useSettingsRevision(configuration?.documents.application?.revision);
  useEffect(() => provideValuesOnScreen(editor.valueOf), [editor.valueOf]);

  const left = setupLeft(configuration?.setup);
  const subjects = configuration ? catalogue.subjects : EXPECTED_SUBJECTS;
  const { searching } = search;
  const { own, listed } = shownOf(subjects, address, searching, failed !== null);
  const hits = searching && configuration ? found(search, settings, left) : null;
  const field = useRef<HTMLInputElement>(null);
  useFindShortcut(field);
  useLoadWhen(configuration !== null, Summary);
  const showAll = () => {
    search.showAll();
    field.current?.focus({ preventScroll: true });
  };
  useEscape(searching, 'page', showAll);

  return (
    <AdminPage section="settings">
      {/* The capture comes before the links' own handlers, which would ask the server. */}
      <div onClickCapture={follow} className="contents">
        <SettingsHead
          subject={current}
          own={own}
          heading={heading}
          search={search}
          field={field}
          found={hits ? foundInWords(search, hits, left) : ''}
          reading={settings.reading}
          onRefresh={() => void settings.retry()}
        />
        <div className="grid items-start gap-x-12 min-[900px]:grid-cols-[168px_minmax(0,736px)] min-[900px]:max-[1179px]:gap-x-8 min-[1180px]:grid-cols-[184px_minmax(0,736px)]">
          <Rail
            subjects={subjects}
            current={own ? listed?.key : searching ? undefined : null}
            unsaved={unsavedIn(settings)}
          />
          <div className="min-w-0">
            <SettingHistoryProvider settings={settings} servers={servers} onDenied={denied}>
              {own ? null : (
                <Overview
                  search={search}
                  hits={hits}
                  subjects={subjects}
                  settings={settings}
                  servers={servers}
                  left={left}
                  onShowAll={showAll}
                />
              )}
              {own && !configuration ? <Unread {...settings} /> : null}
              <SubjectContent
                current={searching ? null : current}
                addressed={addressed}
                listed={listed}
                settings={settings}
                servers={servers}
                heading={heading}
                onDenied={denied}
              />
              {configuration && failed ? <StaleNotice {...settings} /> : null}
              <ValueEditing editor={editor} counts={COUNTS} takesNote inside={isSettings} />
            </SettingHistoryProvider>
          </div>
        </div>
      </div>
    </AdminPage>
  );
}
