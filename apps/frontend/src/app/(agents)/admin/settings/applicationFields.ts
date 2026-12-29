import type { Saved, SettingField } from '@/components/features/admin/values/types';
import type { AdminSettingDefinition, AgentAdminSettings } from '@/lib/api/adminSettings';

import { ISSUER_KEY } from './IssuerChangeImpact';
import {
  applicationCategory,
  compareCategories,
  HOSTED_CATEGORIES,
  organizeCategory,
} from './settingsOrganization';
import { namedOptions } from './settingValues';
import { WEB_APP_URL, webAppUrlWarning } from './webAppUrl';

/** The one document that holds every application setting. */
export const APPLICATION = 'application';
/** The usual limit of a text: `Setting.length_limit` on the server. A longer one has paragraphs. */
const USUAL_LENGTH = 4096;
const GITHUB_APP_PRIVATE_KEY = 'github_app_private_key';

function kindOf(definition: AdminSettingDefinition): SettingField['kind'] {
  if (definition.secret) return 'secret';
  if (definition.kind === 'boolean') return 'boolean';
  if (definition.choices?.length || namedOptions(definition.key)) return 'choice';
  if (definition.kind !== 'string') return 'number';
  return (definition.maximum_length ?? 0) > USUAL_LENGTH ? 'longText' : 'text';
}

const choicesOf = ({ key, choices }: AdminSettingDefinition) =>
  namedOptions(key) ?? choices?.map((value) => ({ value, label: value || 'Not set' }));

/** The key takes precedence, which says neither that it is in use nor that a file is readable. */
function descriptionOf({ key, description }: AdminSettingDefinition, configured: boolean) {
  const note = configured && key === GITHUB_APP_PRIVATE_KEY;
  return note ? `${description} The saved key takes precedence over a mounted one.` : description;
}

/** Only a key that saved credentials are encrypted with is a secret that cannot be replaced. */
const fixedBy = ({ secret }: AdminSettingDefinition) =>
  secret ? 'Cannot be replaced' : 'Set by the deployment';

function toField(
  definition: AdminSettingDefinition,
  path: string[],
  snapshot: AgentAdminSettings,
): SettingField {
  const { key } = definition;
  return {
    document: APPLICATION,
    key,
    label: definition.label,
    path,
    kind: kindOf(definition),
    default: definition.secret ? false : definition.default,
    description: descriptionOf(definition, snapshot.secret_configured[key]),
    guide: definition.guide,
    choices: choicesOf(definition),
    unit: definition.unit,
    integer: definition.kind === 'integer',
    minimum: definition.minimum,
    maximum: definition.maximum,
    maximumLength: definition.maximum_length,
    minimumBytes: definition.minimum_bytes,
    readOnly: definition.read_only ? fixedBy(definition) : undefined,
    consequence: key === ISSUER_KEY ? { when: 'changed', count: 'provider_links' } : undefined,
    warn: key === WEB_APP_URL ? webAppUrlWarning : undefined,
  };
}

/** The settings of one category, in the order of the page. */
export interface ApplicationCategory {
  name: string;
  groups: { title: string; fields: SettingField[] }[];
  /** Folded, since most deployments keep them at their defaults. */
  advanced: { title: string; fields: SettingField[] }[];
}

export function applicationCategories(snapshot: AgentAdminSettings | null): ApplicationCategory[] {
  if (!snapshot) return [];
  const byCategory = new Map<string, AdminSettingDefinition[]>();
  for (const definition of snapshot.definitions) {
    const category = applicationCategory(definition);
    byCategory.set(category, [...(byCategory.get(category) ?? []), definition]);
  }
  return [...byCategory]
    .sort(([first], [second]) => compareCategories(first, second))
    .map(([name, definitions]) => {
      const { groups, advanced } = organizeCategory(definitions);
      const section = HOSTED_CATEGORIES.get(name)?.section ?? name;
      const toFields = (group: (typeof groups)[number]) => ({
        title: group.title,
        fields: group.fields.map((field) => toField(field, [section, group.title], snapshot)),
      });
      return { name, groups: groups.map(toFields), advanced: advanced.map(toFields) };
    });
}

export function savedIn(snapshot: AgentAdminSettings | null, field: SettingField): Saved {
  const { key } = field;
  return {
    value:
      field.kind === 'secret'
        ? (snapshot?.secret_configured[key] ?? false)
        : (snapshot?.values[key] ?? field.default),
  };
}
