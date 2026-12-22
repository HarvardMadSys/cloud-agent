import { applicationCategoryTab as category } from './settingsOrganization';

export interface SettingsTab {
  id: string;
  label: string;
  /** Where it is not the page's English. */
  lang?: string;
  /** Where it is not English. */
  description?: string;
}

/**
 * Servers come in the order they are set up. A tab not listed here, such as a category the registry
 * adds later, follows them all.
 */
const SECTION_ORDER = [
  category('General'),
  // `application` stands in for the categories while they load.
  'application',
  category('Accounts'),
  category('Content'),
  'models',
  category('Integrations'),
  'compute',
  'sandbox',
  'versions',
  category('Operations'),
  'admin-tokens',
];

function rank({ id }: SettingsTab): number {
  const position = SECTION_ORDER.indexOf(id);
  return position === -1 ? SECTION_ORDER.length : position;
}

export function orderSettingsTabs(tabs: SettingsTab[]): SettingsTab[] {
  return [...tabs].sort((first, second) => rank(first) - rank(second));
}
