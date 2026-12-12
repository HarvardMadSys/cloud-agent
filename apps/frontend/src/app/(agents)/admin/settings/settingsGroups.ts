import { applicationCategoryTab } from './settingsOrganization';

/** One entry in the admin settings navigation. */
export interface SettingsTab {
  id: string;
  label: string;
  /** The label's language, where it is not the page's English. */
  lang?: string;
}

/** A labelled run of settings tabs in the navigation. */
export interface SettingsTabGroup {
  id: string;
  label: string;
  tabs: SettingsTab[];
}

/** A group's members, by tab id. */
interface GroupDefinition {
  id: string;
  label: string;
  members: string[];
}

/** The tab id of a registry category, for one shown on a tab of its own. */
const category = applicationCategoryTab;

/**
 * The navigation groups, in the order they appear. Within a group, tabs keep
 * the order listed here. A tab no group names joins Other, so a category the
 * registry adds later stays reachable.
 */
const GROUPS: GroupDefinition[] = [
  {
    id: 'workspace',
    label: 'Workspace',
    // `application` stands in for the categories while they load.
    members: [category('General'), category('Accounts'), category('Content'), 'application'],
  },
  {
    id: 'integrations',
    label: 'Integrations',
    members: [category('Source control'), category('MCP'), category('Web search'), 'models'],
  },
  { id: 'sandbox', label: 'Sandbox servers', members: ['sandbox', 'versions', 'cloudlab'] },
  { id: 'system', label: 'System', members: [category('Security'), category('Operations')] },
];

const OTHER_GROUP = { id: 'other', label: 'Other' };

/** The group whose tabs configure every sandbox server. */
export const SANDBOX_SERVERS_GROUP = 'sandbox';

function memberRank(tab: SettingsTab): { group: number; position: number } {
  for (const [group, { members }] of GROUPS.entries()) {
    const position = members.indexOf(tab.id);
    if (position !== -1) return { group, position };
  }
  return { group: GROUPS.length, position: 0 };
}

/**
 * Sorts `tabs` into their navigation groups, leaving out empty ones. Tabs that
 * share a rank, such as every tab under Other, keep the order they came in.
 */
export function groupSettingsTabs(tabs: SettingsTab[]): SettingsTabGroup[] {
  const groups = [...GROUPS, OTHER_GROUP].map(({ id, label }) => ({
    id,
    label,
    tabs: [] as { tab: SettingsTab; position: number; index: number }[],
  }));
  tabs.forEach((tab, index) => {
    const { group, position } = memberRank(tab);
    groups[group].tabs.push({ tab, position, index });
  });
  const byRank = (first: { position: number; index: number }, second: typeof first) =>
    first.position - second.position || first.index - second.index;
  return groups
    .filter(({ tabs: members }) => members.length > 0)
    .map(({ id, label, tabs: members }) => ({
      id,
      label,
      tabs: members.sort(byRank).map(({ tab }) => tab),
    }));
}

/** The navigation group a tab is shown in. */
export function settingsTabGroup(groups: SettingsTabGroup[], tabId: string): string | undefined {
  return groups.find(({ tabs }) => tabs.some(({ id }) => id === tabId))?.id;
}
