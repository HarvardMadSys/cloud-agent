'use client';

import Link from 'next/link';
import { useT } from '@/components/providers';
import {
  GettingStartedProgress,
  GettingStartedSettings,
} from '@/components/features/settings/GettingStartedSettings';
import { SettingsPage } from '@/components/features/settings/SettingsPage';
import { SETTINGS_PATHS } from '@/components/features/settings/navigation';

export default function GettingStartedPage() {
  const t = useT();
  return (
    <SettingsPage title={t('gettingStarted.title')} description={t('settings.helpDescription')}>
      <GettingStartedProgress />
      <p className="mt-3 max-w-md px-2 text-sm leading-6 text-muted">
        <Link
          href={SETTINGS_PATHS.environments}
          className="ui-focus-ring rounded text-foreground underline underline-offset-4"
        >
          {t('settings.helpEnvironment')}
        </Link>
      </p>
      <GettingStartedSettings />
    </SettingsPage>
  );
}
