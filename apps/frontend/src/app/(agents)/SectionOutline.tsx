'use client';

import { useLayoutEffect, type ReactNode } from 'react';
import { useDocumentTitle } from '@/components/DocumentTitle';
import { useLocale, useT } from '@/components/providers';
import { adminSectionAt } from '@/components/features/admin/adminSections';
import { ArchiveOutline } from '@/components/features/agents/sidebar/ArchiveOutline';
import { SettingsGroup, SettingsRow, SettingsSection } from '@/components/features/settings/layout';
import { SETTINGS_PATHS, USAGE_PATH } from '@/components/features/settings/navigation';
import { SettingsPage } from '@/components/features/settings/SettingsPage';
import { LOCALE_HTML_LANG } from '@/lib/i18n/locales';
import type { TranslationKey } from '@/lib/i18n/translate';
import { useSkeleton } from '@/lib/useSkeleton';
import { Bone } from '@/components/ui/Bone';
import { PageHeader } from '@/components/ui/PageHeader';
import { ADMIN_PAGE } from './admin/adminPage';

/** What a settings page's header says, and the action beside it where it has one. */
interface SettingsHead {
  title: TranslationKey;
  description: TranslationKey;
  action?: TranslationKey;
}

const SETTINGS_HEADS: Record<(typeof SETTINGS_PATHS)[keyof typeof SETTINGS_PATHS], SettingsHead> = {
  [SETTINGS_PATHS.profile]: {
    title: 'settings.general',
    description: 'settings.personalDescription',
  },
  [SETTINGS_PATHS.account]: { title: 'security.title', description: 'security.description' },
  [SETTINGS_PATHS.models]: {
    title: 'settings.models.title',
    description: 'settings.models.description',
  },
  [SETTINGS_PATHS.memory]: {
    title: 'settings.memory.title',
    description: 'settings.memory.description',
  },
  [SETTINGS_PATHS.shortcuts]: {
    title: 'settings.shortcuts.title',
    description: 'settings.shortcuts.description',
  },
  [SETTINGS_PATHS.plugins]: {
    title: 'settings.plugins',
    description: 'settings.pluginsDescription',
  },
  [SETTINGS_PATHS.integrations]: {
    title: 'settings.integrations',
    description: 'settings.integrationsDescription',
  },
  [SETTINGS_PATHS.ssh]: {
    title: 'settings.ssh',
    description: 'ssh.description',
    action: 'ssh.add',
  },
  [SETTINGS_PATHS.environments]: {
    title: 'settings.environments',
    description: 'environment.description',
    action: 'environment.new',
  },
  [SETTINGS_PATHS.teams]: {
    title: 'teams.title',
    description: 'teams.description',
    action: 'teams.create.label',
  },
  [SETTINGS_PATHS.help]: {
    title: 'gettingStarted.title',
    description: 'settings.helpDescription',
  },
};

const USAGE_HEAD: SettingsHead = {
  title: 'settings.usage.title',
  description: 'settings.usage.description',
};

/**
 * What stands under the heading, drawn once the wait is long enough to need it. A page whose own
 * outline is drawn under the same `name` goes on from this one (`useSkeleton`).
 */
function Waiting({ name, children }: { name: string; children: ReactNode }) {
  const t = useT();
  const { phase } = useSkeleton(true, name);
  return (
    <>
      <p role="status" className="sr-only">
        {t('common.loading')}
      </p>
      <div aria-hidden="true" className={phase === 'waiting' ? 'invisible' : 'ui-enter'}>
        {children}
      </div>
    </>
  );
}

function SettingsOutline({ name, head }: { name: string; head: SettingsHead }) {
  const t = useT();
  return (
    <SettingsPage
      title={t(head.title)}
      description={t(head.description)}
      action={
        head.action ? (
          <button type="button" disabled className="ui-button ui-button-secondary">
            {t(head.action)}
          </button>
        ) : undefined
      }
    >
      <Waiting name={name}>
        <SettingsSection>
          <SettingsGroup>
            <SettingsRow description={t('common.loading')} />
          </SettingsGroup>
        </SettingsSection>
      </Waiting>
    </SettingsPage>
  );
}

function AdminOutline({ path }: { path: string }) {
  const { locale, t } = useLocale();
  const section = adminSectionAt(path);
  const key = section?.key ?? 'overview';
  useDocumentTitle({ key: `pageTitle.admin.${key === 'runs' ? 'activity' : key}` });
  // Users is the one page of the console whose own words are translated.
  const translated = key === 'users';
  return (
    <div
      lang={translated ? LOCALE_HTML_LANG[locale] : 'en'}
      className="admin-canvas flex min-h-full min-w-0 flex-col"
    >
      <div className="min-w-0 flex-1">
        <section className={ADMIN_PAGE}>
          <PageHeader
            oneLine
            title={translated ? t('adminAccounts.section') : (section?.label ?? '')}
            description=""
          />
          <Waiting name={`admin:${key}`}>
            <div className="mt-6 space-y-2">
              {[0, 1, 2, 3].map((row) => (
                <Bone key={row} className="h-7" />
              ))}
            </div>
          </Waiting>
        </section>
      </div>
    </div>
  );
}

/**
 * The page at `path` until its route is here: its own heading, where the page has it, over an
 * outline. `SectionLink` lists what can be opened this way.
 */
export function SectionOutline({ path }: { path: string }) {
  // The page left may have been scrolled, and the workspace keeps its place.
  useLayoutEffect(() => {
    document.getElementById('agents-workspace')?.scrollTo({ top: 0 });
  }, []);
  if (path === '/archived') return <ArchiveOutline />;
  if (path === USAGE_PATH) return <SettingsOutline name={path} head={USAGE_HEAD} />;
  if (path in SETTINGS_HEADS) {
    const head = SETTINGS_HEADS[path as keyof typeof SETTINGS_HEADS];
    return <SettingsOutline name={path} head={head} />;
  }
  return <AdminOutline path={path} />;
}
