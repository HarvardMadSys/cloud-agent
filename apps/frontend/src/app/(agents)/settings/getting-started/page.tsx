'use client';

import Link from 'next/link';
import { useT } from '@/components/providers';
import {
  GettingStartedProgress,
  GettingStartedSettings,
} from '@/components/features/settings/GettingStartedSettings';
import { SettingsGroup, SettingsRow, SettingsSection } from '@/components/features/settings/layout';
import { SettingsPage } from '@/components/features/settings/SettingsPage';
import { SETTINGS_PATHS } from '@/components/features/settings/navigation';

export default function GettingStartedPage() {
  const t = useT();
  return (
    <SettingsPage title={t('gettingStarted.title')} description={t('settings.helpDescription')}>
      <SettingsSection>
        <GettingStartedProgress />
        <SettingsGroup>
          <SettingsRow
            title={
              <Link
                href={SETTINGS_PATHS.environments}
                className="ui-focus-ring rounded underline-offset-4 hover:underline"
              >
                {t('settings.helpEnvironment')}
              </Link>
            }
          />
          <GettingStartedSettings />
        </SettingsGroup>
      </SettingsSection>
    </SettingsPage>
  );
}
