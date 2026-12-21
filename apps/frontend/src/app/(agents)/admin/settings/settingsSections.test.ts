import { describe, expect, it } from 'vitest';

import { categoryTabKey } from './settingsOrganization';
import { orderSettingsTabs, type SettingsTab } from './settingsSections';

const tab = (label: string, id = categoryTabKey(label)): SettingsTab => ({
  id,
  label,
});

const FIXED = [
  tab('Sandbox', 'sandbox'),
  tab('Agent versions', 'versions'),
  tab('Compute', 'compute'),
  tab('Models', 'models'),
];

const labels = (tabs: SettingsTab[]) => orderSettingsTabs(tabs).map(({ label }) => label);

describe('orderSettingsTabs', () => {
  it('lists the sections in one fixed order, whatever order they come in', () => {
    const categories = ['Operations', 'Integrations', 'Content', 'Accounts', 'General'].map(
      (label) => tab(label),
    );
    expect(labels([...FIXED, ...categories])).toEqual([
      'General',
      'Accounts',
      'Content',
      'Models',
      'Integrations',
      'Compute',
      'Sandbox',
      'Agent versions',
      'Operations',
    ]);
  });

  it('keeps a category it does not name reachable after the rest, in the order it came', () => {
    expect(labels([tab('Future'), tab('General'), tab('Another'), ...FIXED])).toEqual([
      'General',
      'Models',
      'Compute',
      'Sandbox',
      'Agent versions',
      'Future',
      'Another',
    ]);
  });

  it('places the loading Application tab first', () => {
    expect(labels([...FIXED, tab('Application', 'application')])).toEqual([
      'Application',
      'Models',
      'Compute',
      'Sandbox',
      'Agent versions',
    ]);
  });

  it('does not match a fixed tab by a category that shares its label', () => {
    // A registry category named "Sandbox" is hosted on the Sandbox tab, never a
    // tab of its own; one called "sandbox" is an unknown category, listed last.
    expect(labels([tab('sandbox'), tab('Sandbox', 'sandbox')])).toEqual(['Sandbox', 'sandbox']);
  });
});
