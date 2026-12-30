'use client';

import { useT } from '@/components/providers';
import {
  McpConnectionsSection,
  type McpAuthorizationResult,
} from '@/components/features/agents/mcp/McpConnectionsSection';
import { SkillsSection } from '@/components/features/agents/skills/SkillsSection';
import { SettingsPage } from '@/components/ui/SettingsPage';
import '@/lib/i18n/dictionaries/settings';

export function PluginsSettingsView({
  authorizationResult,
}: {
  authorizationResult?: McpAuthorizationResult;
}) {
  const t = useT();
  return (
    <SettingsPage title={t('settings.plugins')}>
      <div id="settings-mcp" className="peer">
        <McpConnectionsSection authorizationResult={authorizationResult} />
      </div>
      {/* A phone shows them once the servers over them are read: these would push them down. */}
      <div id="settings-skills" className="phone:peer-has-[[data-loading]]:invisible">
        <SkillsSection />
      </div>
    </SettingsPage>
  );
}
