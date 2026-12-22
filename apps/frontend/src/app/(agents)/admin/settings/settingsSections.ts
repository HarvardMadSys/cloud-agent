import { applicationCategoryTab } from './settingsOrganization';

/** One entry in the admin settings navigation. */
export interface SettingsTab {
  id: string;
  label: string;
  /** The label's language, where it is not the page's English. */
  lang?: string;
  /** What the section sets, in the label's language, where that is not English. */
  description?: string;
}

/** The tab id of a registry category, for one shown on a tab of its own. */
const category = applicationCategoryTab;

/**
 * The settings sections in the order the navigation lists them: the workspace,
 * what its agents use, the servers they run on, the deployment's own
 * operation, then the tokens automation reaches the admin API with. Servers
 * come in the order they are set up: Compute first. A tab not listed here,
 * such as a category the registry adds later, follows them all, in the order
 * it came.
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

/** `tabs` in navigation order. Tabs of equal rank keep the order they came in. */
export function orderSettingsTabs(tabs: SettingsTab[]): SettingsTab[] {
  return tabs
    .map((tab, index) => ({ tab, index }))
    .sort((first, second) => rank(first.tab) - rank(second.tab) || first.index - second.index)
    .map(({ tab }) => tab);
}
