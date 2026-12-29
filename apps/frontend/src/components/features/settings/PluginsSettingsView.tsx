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
      <div id="settings-mcp">
        <McpConnectionsSection authorizationResult={authorizationResult} />
      </div>
      <div id="settings-skills">
        <SkillsSection />
      </div>
    </SettingsPage>
  );
}
