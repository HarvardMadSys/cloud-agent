import type { ChangedSetting, SavedSetupValues } from '@/lib/api/compute';
import { APIError } from '@/lib/utils/errors';

/** What the form shows for saved values, each field as it is typed. */
export function fieldsOf(values: SavedSetupValues | null | undefined) {
  return {
    address: values?.control.address?.trim() ?? '',
    port: String(values?.control.port ?? 22),
    username: values?.control.username ?? '',
    pool: values?.chat_network_pool ?? '',
    dns: values?.dns_server ?? '',
    blocked: values?.protected_cidrs?.join('\n') ?? '',
    slots: String(values?.slots ?? 2),
  };
}
export type Fields = ReturnType<typeof fieldsOf>;
export type Field = keyof Fields;

/** Tells saved values from others. The SSH key is none of them, since each run names its own. */
export const valuesSignature = (values: SavedSetupValues | null | undefined) =>
  JSON.stringify(fieldsOf(values));

/** By where a run's request has the value. The setting that keeps it is named after that. */
const FIELDS: Record<string, Field | undefined> = {
  'control.address': 'address',
  'control.port': 'port',
  'control.username': 'username',
  chat_network_pool: 'pool',
  dns_server: 'dns',
  protected_cidrs: 'blocked',
  slots: 'slots',
};

export type ChangedFields = Partial<Record<Field, ChangedSetting>>;

/** The fields whose saved value somebody else changed, where a run was refused for that. */
export function changedFields(cause: unknown): ChangedFields | null {
  if (!(cause instanceof APIError) || cause.code !== 'configuration_changed') return null;
  const settings = (cause.details?.settings ?? []) as ChangedSetting[];
  const changed: ChangedFields = {};
  for (const one of settings) {
    const field = FIELDS[one.key.slice(one.key.indexOf('.') + 1)];
    if (field) changed[field] = one;
  }
  return Object.keys(changed).length ? changed : null;
}

/** A changed value as its field takes it: the entries of a list one to a line. */
export const typed = ({ value }: ChangedSetting) =>
  typeof value === 'string' ? value.split(', ').join('\n') : String(value ?? '');
