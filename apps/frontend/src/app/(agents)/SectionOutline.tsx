'use client';

import { useLayoutEffect } from 'react';
import { useT } from '@/components/providers';
import { ArchiveOutline } from '@/components/features/agents/sidebar/ArchiveOutline';
import { SettingsGroup, SettingsRow, SettingsSection } from '@/components/features/settings/layout';
import { SETTINGS_PATHS, USAGE_PATH } from '@/components/features/settings/navigation';
import { SettingsPage } from '@/components/features/settings/SettingsPage';
import type { TranslationKey } from '@/lib/i18n/translate';
import { DeferredAdminOutline } from './admin/DeferredAdminOutline';
import { Waiting } from './OutlineWaiting';

/** What a settings page's header says, and the action beside it where it has one. */
interface SettingsHead {
  title: TranslationKey;
  action?: TranslationKey;
}

const SETTINGS_HEADS: Record<(typeof SETTINGS_PATHS)[keyof typeof SETTINGS_PATHS], SettingsHead> = {
  [SETTINGS_PATHS.profile]: {
    title: 'settings.general',
  },
  [SETTINGS_PATHS.account]: { title: 'security.title' },
  [SETTINGS_PATHS.models]: {
    title: 'settings.models.title',
  },
  [SETTINGS_PATHS.memory]: {
    title: 'settings.memory.title',
  },
  [SETTINGS_PATHS.shortcuts]: {
    title: 'settings.shortcuts.title',
  },
  [SETTINGS_PATHS.plugins]: {
    title: 'settings.plugins',
  },
  [SETTINGS_PATHS.integrations]: {
    title: 'settings.integrations',
  },
  [SETTINGS_PATHS.ssh]: {
    title: 'settings.ssh',
    action: 'ssh.add',
  },
  [SETTINGS_PATHS.environments]: {
    title: 'settings.environments',
    action: 'environment.new',
  },
  [SETTINGS_PATHS.teams]: {
    title: 'teams.title',
    action: 'teams.create.label',
  },
  [SETTINGS_PATHS.help]: {
    title: 'gettingStarted.title',
  },
};

const USAGE_HEAD: SettingsHead = {
  title: 'usage.title',
};

function SettingsOutline({ name, head }: { name: string; head: SettingsHead }) {
  const t = useT();
  return (
    <SettingsPage
      title={t(head.title)}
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
  return <DeferredAdminOutline path={path} />;
}
