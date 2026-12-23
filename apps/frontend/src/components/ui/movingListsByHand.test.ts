import { describe, expect, it } from 'vitest';
import { read, sources } from '@/styles/colorTestSupport';

/**
 * Fails when a list whose rows can go, a section that opens in place, or what a table row opens is
 * drawn without the part that moves it: it would jump where the same thing slides elsewhere.
 */

const files = sources().map((path) => [path, read(path)] as const);

function filesWith(pattern: RegExp, but: RegExp = /$^/): string[] {
  expect(files.length).toBeGreaterThan(100);
  return files
    .filter(([, text]) => pattern.test(text) && !but.test(text))
    .map(([path]) => path)
    .sort();
}

describe('lists and sections that move', () => {
  it('open the details of a table row with TableDetailRow', () => {
    expect(filesWith(/<td[^>]*\bcolSpan=/)).toEqual([
      // One cell where two columns say the same.
      'app/(agents)/admin/users/ActionComparison.tsx',
      // Lines of a timetable that are always there.
      'components/features/agents/trajectory/SetupStepDetails.tsx',
      'components/ui/TableDetailRow.tsx',
    ]);
  });

  it('ask a question in place inside Disclosing, or in the details of a SettingsRow', () => {
    expect(filesWith(/<ConfirmInline\b/, /<Disclosing|\bdetails=\{/)).toEqual([
      // Asked in the place of the buttons that raised it.
      'app/(agents)/admin/users/AccountActions.tsx',
    ]);
  });

  it('say which rows a group has, where they can come and go', () => {
    const mapped = /<SettingsGroup(?![^>]*\brows=)[^>]*>\s*\{[^<]*\.map\(/;
    expect(filesWith(mapped)).toEqual([
      // As many as there are providers, steps, shortcuts.
      'components/features/agents/IntegrationsView.tsx',
      'components/features/settings/GettingStartedSettings.tsx',
      'components/features/settings/KeyboardShortcutsSettings.tsx',
      // Nothing here adds or removes one: models an administrator chose, requests a team answers.
      'components/features/settings/ModelStatusList.tsx',
      'components/features/settings/ProvidedModelsCard.tsx',
      'components/features/teams/TeamsSettingsView.tsx',
    ]);
  });
});
