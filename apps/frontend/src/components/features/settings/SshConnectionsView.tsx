'use client';

import { useRef } from 'react';
import { useT } from '@/components/providers';
import { SshServersSection } from '@/components/features/agents/ssh/SshServersSection';
import { SettingsPage } from './SettingsPage';

export function SshConnectionsView() {
  const t = useT();
  const heading = useRef<HTMLHeadingElement>(null);
  return (
    <SshServersSection
      heading={heading}
      frame={(action, body) => (
        <SettingsPage
          title={t('settings.ssh')}
          description={t('ssh.description')}
          headingRef={heading}
          action={action}
        >
          {body}
        </SettingsPage>
      )}
    />
  );
}
