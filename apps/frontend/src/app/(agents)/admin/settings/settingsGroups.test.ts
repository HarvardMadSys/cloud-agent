import { describe, expect, it } from 'vitest';

import { groupSettingsTabs, settingsTabGroup, type SettingsTab } from './settingsGroups';

const tab = (label: string, id = `application-${encodeURIComponent(label)}`): SettingsTab => ({
  id,
  label,
});

const FIXED = [
  tab('Sandbox', 'sandbox'),
  tab('Agent versions', 'versions'),
  tab('CloudLab', 'cloudlab'),
  tab('Models', 'models'),
];

function summary(tabs: SettingsTab[]) {
  return groupSettingsTabs(tabs).map(({ label, tabs: members }) => [
    label,
    members.map(({ label: name }) => name),
  ]);
}

describe('groupSettingsTabs', () => {
  it('groups the tabs by what they configure, in a fixed order whatever order they come in', () => {
    const categories = [
      'Operations',
      'Security',
      'Web search',
      'MCP',
      'Source control',
      'Content',
      'Accounts',
      'General',
    ].map((label) => tab(label));
    expect(summary([...FIXED, ...categories])).toEqual([
      ['Workspace', ['General', 'Accounts', 'Content']],
      ['Integrations', ['Source control', 'MCP', 'Web search', 'Models']],
      ['Sandbox servers', ['Sandbox', 'Agent versions', 'CloudLab']],
      ['System', ['Security', 'Operations']],
    ]);
  });

  it('keeps a category no group names reachable under Other, in the order it came', () => {
    expect(summary([tab('Future'), tab('General'), tab('Another'), ...FIXED])).toEqual([
      ['Workspace', ['General']],
      ['Integrations', ['Models']],
      ['Sandbox servers', ['Sandbox', 'Agent versions', 'CloudLab']],
      ['Other', ['Future', 'Another']],
    ]);
  });

  it('places the loading Application tab first and leaves out empty groups', () => {
    expect(summary([...FIXED, tab('Application', 'application')])).toEqual([
      ['Workspace', ['Application']],
      ['Integrations', ['Models']],
      ['Sandbox servers', ['Sandbox', 'Agent versions', 'CloudLab']],
    ]);
  });

  it('does not match a fixed tab by a category that shares its label', () => {
    // A registry category named "Sandbox" is hosted on the Sandbox tab, never
    // a tab of its own; one called "sandbox" is an unknown category.
    expect(settingsTabGroup(groupSettingsTabs([tab('sandbox')]), 'application-sandbox')).toBe(
      'other',
    );
  });
});
