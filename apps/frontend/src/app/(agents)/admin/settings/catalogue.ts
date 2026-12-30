// The settings pages as the server publishes them, in the form the value parts take. What a setting
// is called, where it stands and what it accepts is declared with it on the server.
import type {
  Rollout,
  Saved,
  SavedAt,
  SettingField,
  SettingValue,
  ValueRef,
} from '@/components/features/admin/values/types';
import type { ValueReader } from '@/components/features/admin/values/useValueEditor';
import { idOf, refOf, saidInRow, sameValue } from '@/components/features/admin/values/words';
import type { Configuration, SettingDefinition, SettingState } from '@/lib/api/adminConfiguration';

import { settingsOfOneServer } from '../reads/settings';
import { IN_FORMS, settingHref } from './settingsInForms';
import { SETTINGS } from './subjects';
import { WEB_APP_URL, webAppUrlWarning } from './webAppUrl';

export interface SettingGroup {
  title: string;
  fields: SettingField[];
}

/** One page of the settings, at `/admin/settings/<key>`. */
export interface Subject {
  key: string;
  title: string;
  /** The heading it is listed under. */
  section: string;
  groups: SettingGroup[];
  /** Folded, since most deployments keep them at their defaults. */
  advanced: SettingGroup[];
}

/** The servers a setting can name, as the pool answers them. */
export interface ServerChoices {
  /** By host id. */
  names: ReadonlyMap<string, string>;
  /** Those that can take a new sandbox now. Null until they are read. */
  available: readonly string[] | null;
  /**
   * How many there are, as their page counts them, or how many report in where what the console
   * has created cannot be read. Null until that is read, and left out where nothing can be.
   */
  count?: number | null;
}

export type When = Record<string, SettingValue>[];

export interface Catalogue {
  subjects: Subject[];
  /** Every setting that has a row, in the order of the pages. */
  fields: SettingField[];
  /** Every setting that is published. A record of a change may be about any of them. */
  published: SettingField[];
  /** What is set on a server's own page alone: how many turns it runs, and its lease. */
  ofOneServer: SettingField[];
  definitions: ReadonlyMap<string, SettingDefinition>;
  /** On what other values a setting depends. */
  when: ReadonlyMap<string, When>;
}

const stateOf = ({ documents }: Configuration, document: string, key: string) =>
  documents[document as keyof Configuration['documents']]?.settings[key];

/** The entries of a list, which is stored as one text. */
export const entriesOf = (text: string) =>
  text
    .split(',')
    .map((entry) => entry.trim())
    .filter(Boolean);

/** `value` as the server sends it, as the control of `definition` takes it. */
export function valueFrom(definition: SettingDefinition, value: unknown): SettingValue {
  if (definition.secret) return Boolean(value);
  // One that says what it is while it has no value has no default either.
  const saved = value ?? definition.default ?? '';
  return definition.comma_separated ? entriesOf(String(saved)) : (saved as SettingValue);
}

/** A list goes back as the text it is stored as. */
export const valueToSend = (value: SettingValue | null) =>
  Array.isArray(value) ? value.join(',') : value;

function kindOf(definition: SettingDefinition): SettingField['kind'] {
  if (definition.secret) return 'secret';
  if (definition.choices || definition.refers_to) return 'choice';
  if (definition.comma_separated) return 'list';
  if (definition.kind === 'boolean') return 'boolean';
  if (definition.kind !== 'string') return 'number';
  return definition.multiline ? 'longText' : 'text';
}

const nameOf = ({ names }: ServerChoices, host: string) => names.get(host) ?? host;

/** Any server, then by name those that can take a sandbox now and the saved one in any state. */
function serverChoices(servers: ServerChoices, saved: string) {
  const hosts = new Set(servers.available);
  if (saved) hosts.add(saved);
  const choices = [...hosts].map((host) => ({ value: host, label: nameOf(servers, host) }));
  choices.sort((a, b) => a.label.localeCompare(b.label, 'en', { numeric: true }));
  return [{ value: '', label: 'Any server' }, ...choices];
}

const isEmpty = (value: SettingValue | undefined) =>
  Array.isArray(value) ? value.length === 0 : value === '';

function warningOf(
  { key, refers_to, when_empty }: SettingDefinition,
  { available }: ServerChoices,
) {
  if (key === WEB_APP_URL) return webAppUrlWarning;
  if (when_empty) return (value: SettingValue) => (isEmpty(value) ? when_empty : null);
  if (refers_to !== 'server' || !available) return undefined;
  return (value: SettingValue) =>
    value && !available.includes(String(value))
      ? 'This server cannot take new sandboxes now.'
      : null;
}

function consequenceOf({ consequence }: SettingDefinition): SettingField['consequence'] {
  if (!consequence) return undefined;
  const { text, count, when, to } = consequence;
  return { text: text ?? undefined, count: count ?? undefined, when: when ?? { to: to ?? '' } };
}

/** The keys of this service, which are only random. Another secret comes from somewhere else. */
const KEYS_SUBJECT = 'security';

const given = <Value>(value: Value | null | undefined) => value ?? undefined;

/** The field of `definition`, whose place `path` names. */
export function toField(
  definition: SettingDefinition,
  path: string[],
  state?: SettingState,
  servers: ServerChoices = { names: new Map(), available: null },
): SettingField {
  const { document, key, choices, refers_to } = definition;
  return {
    document,
    key,
    label: definition.label,
    former: given(definition.former_label),
    searchWords: given(definition.search_words),
    path,
    kind: kindOf(definition),
    default: definition.secret ? false : valueFrom(definition, definition.default),
    unset: given(definition.unset),
    description: given(definition.description),
    guide: given(definition.guide),
    ordered: definition.ordered,
    choices:
      refers_to === 'server' ? serverChoices(servers, String(state?.value ?? '')) : given(choices),
    unit: given(definition.unit),
    integer: definition.kind === 'integer',
    zero: given(definition.zero),
    minimum: given(definition.minimum),
    maximum: given(definition.maximum),
    maximumLength: given(definition.maximum_length),
    minimumBytes: given(definition.minimum_bytes),
    sentTo: given(definition.sent_to),
    appliesTo: given(definition.applies_to),
    consequence: consequenceOf(definition),
    given: given(state?.deployment),
    readOnly: given(state?.read_only),
    warn: warningOf(definition, servers),
  };
}

export function catalogueOf(configuration: Configuration, servers: ServerChoices): Catalogue {
  const definitions = new Map<string, SettingDefinition>();
  const when = new Map<string, When>();
  const all: SettingField[] = [];
  const subjects = configuration.pages.map((page): Subject => {
    const subject: Subject = { ...page, groups: [], advanced: [] };
    for (const published of page.groups) {
      const fields = published.settings.map((definition) => {
        const id = idOf(definition);
        definitions.set(id, definition);
        if (published.when.length) when.set(id, published.when as When);
        const state = stateOf(configuration, definition.document, definition.key);
        return {
          ...toField(definition, [page.title, published.title], state, servers),
          creates: page.key === KEYS_SUBJECT && definition.secret === true,
        };
      });
      all.push(...fields);
      const rows = fields.filter(({ document }) => !IN_FORMS.has(document));
      if (!rows.length) continue;
      const list = published.advanced ? subject.advanced : subject.groups;
      // One title stands over all its parts, each with a condition of its own.
      const last = list.at(-1);
      if (last?.title === published.title) last.fields.push(...rows);
      else list.push({ title: published.title, fields: rows });
    }
    return subject;
  });
  const fields = subjects.flatMap(fieldsOf);
  const ofOneServer = settingsOfOneServer(configuration).map((definition) =>
    toField(definition, definition.document === 'lease' ? ['Lease'] : []),
  );
  const catalogue = { subjects, fields, published: all, ofOneServer, definitions, when };
  warnOfEmpty(catalogue);
  return catalogue;
}

/**
 * That a setting is empty may follow from its own change or from one that makes it apply. The
 * review says what it means at either.
 */
function warnOfEmpty(catalogue: Catalogue) {
  for (const field of catalogue.fields) {
    const told = catalogue.definitions.get(idOf(field))?.when_empty;
    if (!told) continue;
    const warn = (valueOf: ValueReader) =>
      isEmpty(valueOf(field)) && appliesIn(catalogue, field, valueOf) ? told : null;
    const decides = new Set(governorsOf(catalogue, field).flat().map(idOf)).add(idOf(field));
    for (const one of catalogue.fields) if (decides.has(idOf(one))) one.warnInReview = warn;
  }
}

/** The address of a setting. */
export function hrefIn({ subjects }: Pick<Catalogue, 'subjects'>, field: SettingField): string {
  const subject = subjects.find(({ title }) => title === field.path[0]);
  return subject ? settingHref(field.document, subject.key, field.key) : SETTINGS;
}

export const fieldsOf = ({ groups, advanced }: Subject) =>
  [...groups, ...advanced].flatMap((group) => group.fields);

/** Whether the deployment keeps it at another value than the default. A secret has none. */
export const isChanged = (field: SettingField, { value }: Saved) =>
  field.kind !== 'secret' && !sameValue(value, field.default);

/** How far a value has reached the servers. Undefined while none is connected that follows it. */
export function rolloutOf(
  reached: SettingState['servers'],
  servers: ServerChoices,
): Rollout | undefined {
  const { using = 0, not_yet: hosts = [] } = reached ?? {};
  const notYet = hosts.map((host) => nameOf(servers, host));
  return using || notYet.length ? { using, notYet } : undefined;
}

export function savedIn(
  configuration: Configuration,
  { definitions }: Catalogue,
  servers: ServerChoices,
  field: SettingField,
): SavedAt {
  const definition = definitions.get(idOf(field));
  const state = stateOf(configuration, field.document, field.key);
  const { revision = 0 } =
    configuration.documents[field.document as keyof Configuration['documents']] ?? {};
  if (!definition) return { value: field.default, revision };
  const own = Object.entries(state?.servers?.own ?? {});
  return {
    value: valueFrom(definition, definition.secret ? state?.configured : state?.value),
    revision,
    problem: state?.problem ? saidInRow(field, state.problem) : undefined,
    ownOn: own.length
      ? own.map(([host, value]) => ({ server: nameOf(servers, host), value }))
      : undefined,
    rollout: rolloutOf(state?.servers, servers),
  };
}

/** The settings of its own document that say whether `field` applies. */
const governorsOf = ({ when }: Pick<Catalogue, 'when'>, field: SettingField) =>
  (when.get(idOf(field)) ?? []).map((all) =>
    Object.entries(all).map(([key, value]) => ({ ...refOf(field), key, value })),
  );

/** Whether `field` applies while others have the values `valueOf` reads. */
export function appliesIn(
  catalogue: Pick<Catalogue, 'when'>,
  field: SettingField,
  valueOf: ValueReader,
) {
  const alternatives = governorsOf(catalogue, field);
  // One that this page does not know hides nothing.
  const holds = (governor: ValueRef & { value: SettingValue }) =>
    (valueOf(governor) ?? governor.value) === governor.value;
  return !alternatives.length || alternatives.some((all) => all.every(holds));
}

/** The first setting that keeps `field` from applying, which is where a link to it leads. */
export function governorOf(
  catalogue: Pick<Catalogue, 'when' | 'published'>,
  field: SettingField,
  valueOf: ValueReader,
) {
  if (appliesIn(catalogue, field, valueOf)) return null;
  const unmet = governorsOf(catalogue, field)
    .flat()
    .find((governor) => valueOf(governor) !== governor.value);
  return catalogue.published.find((one) => unmet && idOf(one) === idOf(unmet)) ?? null;
}

/** `a`, `a and b`, `a, b and c`. */
export function listed(names: string[]): string {
  const last = names[names.length - 1];
  return names.length > 1 ? `${names.slice(0, -1).join(', ')} and ${last}` : last;
}

/**
 * Saved secrets that a change of `changed` would send somewhere new, by their id, each with what to
 * do about it. The server refuses such a change unless the same save replaces or removes the
 * secret, because a write-only value must not follow its destination unseen.
 */
export function secretsToEnterAgain(
  changed: ReadonlySet<string>,
  configuration: Configuration,
  { definitions }: Catalogue,
): Record<string, string> {
  const found: Record<string, string> = {};
  for (const [id, { document, key, label, secret, sent_to: sentTo }] of definitions) {
    if (!secret || changed.has(id) || !stateOf(configuration, document, key)?.configured) continue;
    const moved = (sentTo ?? [])
      .map((destination) => idOf({ document, key: destination }))
      .filter((destination) => changed.has(destination));
    if (!moved.length) continue;
    found[id] =
      `Enter ${label} again, or remove it, to change ` +
      `${listed(moved.map((destination) => definitions.get(destination)?.label ?? destination))}: ` +
      'a saved secret is sent only where it was entered for.';
  }
  return found;
}

/** The servers that use the saved values of a page, once every server is known. */
export function rollout(configuration: Configuration, subject: Subject, servers: ServerChoices) {
  const behind = new Set<string>();
  let online = 0;
  const count = (using: SettingState['servers']) => {
    if (!using) return;
    online = Math.max(online, using.online);
    using.not_yet?.forEach((host) => behind.add(host));
  };
  const fields = fieldsOf(subject);
  for (const { document, key } of fields) count(stateOf(configuration, document, key)?.servers);
  for (const document of new Set(fields.map((field) => field.document))) {
    count(configuration.documents[document as keyof Configuration['documents']]?.servers);
  }
  return { online, notYet: [...behind].map((host) => nameOf(servers, host)) };
}
