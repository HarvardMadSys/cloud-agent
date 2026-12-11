'use client';

import { useRef } from 'react';
import { useT } from '@/components/providers';
import { SshServersSection } from '@/components/features/agents/ssh/SshServersSection';
import { SettingsPage } from './SettingsPage';

export function SshConnectionsView() {
  const t = useT();
  const heading = useRef<HTMLHeadingElement>(null);
  return (
    <SettingsPage title={t('settings.ssh')} description={t('ssh.description')} headingRef={heading}>
      <SshServersSection heading={heading} />
    </SettingsPage>
  );
}
