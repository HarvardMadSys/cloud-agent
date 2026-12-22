// Deployment site identity, resolved at request time: a deployment that changes its product name
// must not have to rebuild the image. This module is pure; `site.server.ts` supplies the values.
//
// The output is an explicit allowlist, never a spread of `process.env` or of an answer: a field not
// named below cannot reach the browser.

import { agentApiBase } from './env';

/** An empty URL hides its link. */
export interface SiteBranding {
  appName: string;
  orgName: string;
  orgUrl: string;
  statusUrl: string;
  docsUrl: string;
  /** A support page, or `mailto:` and one address. */
  contactUrl: string;
}

/** A label by UI locale (`en`, `zh-CN`), as the deployment wrote it. */
type LocalizedText = Readonly<Record<string, string>>;

export interface TeamMember {
  name: string;
  /** HTTPS, or the control plane's address for a photo that the site files carry. */
  photoUrl?: string;
  website: string;
  badge: LocalizedText;
  roles: LocalizedText[];
}

/** From the site files the deployment mounts on the control plane, not from Admin. */
interface SiteContent {
  /** The footer's GitHub link; empty hides it. */
  sourceUrl: string;
  /** The Team page; empty hides its footer link. */
  team: TeamMember[];
}

export interface PublicAppearance {
  branding: SiteBranding;
  content?: SiteContent;
}

export interface RuntimeSiteConfig extends PublicAppearance {
  deployment?: {
    version: string;
    deployedAt: string;
  };
}

/** Also the context's default, so it is generic: a fallback never names a real site. */
export const NEUTRAL_SITE_CONFIG: RuntimeSiteConfig = {
  branding: {
    appName: 'Cloud Agent',
    orgName: '',
    orgUrl: '',
    statusUrl: '',
    docsUrl: '',
    contactUrl: '',
  },
};

/** Quoted literals, so that the backend suite's inventory test sees them. */
const SITE_CONFIG_ENV = {
  appName: 'AGENT_WEB_APP_NAME',
  orgName: 'AGENT_WEB_ORG_NAME',
  orgUrl: 'AGENT_WEB_ORG_URL',
  statusUrl: 'AGENT_WEB_STATUS_URL',
  docsUrl: 'AGENT_WEB_DOCS_URL',
  contactUrl: 'AGENT_WEB_CONTACT_URL',
  version: 'AGENT_DEPLOYMENT_SHA',
  deployedAt: 'AGENT_WEB_DEPLOYED_AT',
} as const;

type EnvSource = Record<string, string | undefined>;

/** Thrown, not swallowed: a typo in a URL must not silently remove its link. */
export class SiteConfigError extends Error {}

const trimmed = (value: string | undefined): string => (value ?? '').trim();

/** An absolute http(s) URL, kept whole. */
function parseUrl(name: string, raw: string): string {
  let parsed: URL;
  try {
    parsed = new URL(raw);
  } catch {
    throw new SiteConfigError(`${name} is not a valid absolute URL: ${raw}`);
  }
  if (parsed.protocol !== 'http:' && parsed.protocol !== 'https:') {
    throw new SiteConfigError(`${name} must be an http(s) URL, got: ${raw}`);
  }
  return parsed.toString();
}

// The control plane's rule for `site.contact_url`: one plain address, so the link cannot prefill a
// subject, body or extra recipients.
const MAILTO =
  /^mailto:[A-Za-z0-9.!#$%&'*+/=^_`{|}~-]+@[A-Za-z0-9](?:[A-Za-z0-9-]*[A-Za-z0-9])?(?:\.[A-Za-z0-9](?:[A-Za-z0-9-]*[A-Za-z0-9])?)+$/i;

function parseContact(name: string, raw: string): string {
  if (!/^mailto:/i.test(raw)) return parseUrl(name, raw);
  if (!MAILTO.test(raw)) {
    throw new SiteConfigError(`${name} must be mailto: and one address, got: ${raw}`);
  }
  return `mailto:${raw.slice(7)}`;
}

function parseBranding(raw: (key: keyof SiteBranding) => string | undefined): SiteBranding {
  const link = (key: keyof SiteBranding, parse = parseUrl) => {
    const value = trimmed(raw(key));
    return value && parse(SITE_CONFIG_ENV[key], value);
  };
  return {
    appName: trimmed(raw('appName')) || NEUTRAL_SITE_CONFIG.branding.appName,
    orgName: trimmed(raw('orgName')),
    orgUrl: link('orgUrl'),
    statusUrl: link('statusUrl'),
    docsUrl: link('docsUrl'),
    contactUrl: link('contactUrl', parseContact),
  };
}

function deployedAt(env: EnvSource): string {
  const raw = trimmed(env[SITE_CONFIG_ENV.deployedAt]);
  if (!raw) return '';
  const date = new Date(raw);
  if (
    !/^\d{4}-\d{2}-\d{2}T.+(?:Z|[+-]\d{2}:\d{2})$/.test(raw) ||
    !Number.isFinite(date.getTime())
  ) {
    throw new SiteConfigError(
      `${SITE_CONFIG_ENV.deployedAt} must be an ISO timestamp with a timezone`,
    );
  }
  return date.toISOString();
}

export function deploymentVersion(env: EnvSource): string {
  return trimmed(env[SITE_CONFIG_ENV.version]);
}

/** `appearance`, or the neutral one, with the running image's own version and date. */
export function withDeployment(
  appearance: PublicAppearance | null,
  env: EnvSource,
): RuntimeSiteConfig {
  const deployment = { version: deploymentVersion(env), deployedAt: deployedAt(env) };
  return {
    ...(appearance ?? NEUTRAL_SITE_CONFIG),
    ...(deployment.version || deployment.deployedAt ? { deployment } : {}),
  };
}

export function parseRuntimeSiteConfig(env: EnvSource): RuntimeSiteConfig {
  return withDeployment({ branding: parseBranding((key) => env[SITE_CONFIG_ENV[key]]) }, env);
}

/** A label in the reader's locale, else English, else whichever was written. */
export function localizedText(label: LocalizedText, locale: string): string {
  return label[locale] || label['en'] || Object.values(label).find(Boolean) || '';
}

function isRecord(value: unknown): value is Record<string, unknown> {
  return Boolean(value) && typeof value === 'object' && !Array.isArray(value);
}

function parseLabel(value: unknown): LocalizedText | null {
  if (!isRecord(value)) return null;
  const entries = Object.entries(value).filter(
    (entry): entry is [string, string] => typeof entry[1] === 'string' && entry[1].trim() !== '',
  );
  return entries.length ? Object.fromEntries(entries) : null;
}

function optionalHttpUrl(value: unknown): string {
  if (typeof value !== 'string' || !value.trim()) return '';
  try {
    return parseUrl('url', value.trim());
  } catch {
    return '';
  }
}

function parseMember(value: unknown): TeamMember[] {
  if (!isRecord(value) || typeof value.name !== 'string' || !value.name.trim()) return [];
  const roles = Array.isArray(value.roles) ? value.roles.map(parseLabel) : [];
  const photoUrl = optionalPhotoUrl(value.photoUrl);
  return [
    {
      name: value.name.trim(),
      ...(photoUrl ? { photoUrl } : {}),
      website: optionalHttpUrl(value.website),
      badge: parseLabel(value.badge) ?? {},
      roles: roles.filter((role): role is LocalizedText => role !== null),
    },
  ];
}

// Named by its content, so a browser keeps it (`api/site_config.py`).
const SERVED_PHOTO = /^\/v1\/agent\/site-config\/photos\/[0-9a-f]{64}$/;

/** Never the image itself: this configuration is in every document. */
function optionalPhotoUrl(value: unknown): string {
  if (typeof value === 'string' && SERVED_PHOTO.test(value)) return `${agentApiBase}${value}`;
  const url = optionalHttpUrl(value);
  if (!url) return '';
  const parsed = new URL(url);
  return parsed.protocol === 'https:' && !parsed.username && !parsed.password ? url : '';
}

/** Anything malformed is dropped, not thrown, so that it never discards the saved appearance. */
function parseSiteContent(value: unknown): SiteContent | undefined {
  if (!isRecord(value)) return undefined;
  const sourceUrl = optionalHttpUrl(value.sourceUrl);
  const team = Array.isArray(value.team) ? value.team.flatMap(parseMember) : [];
  return sourceUrl || team.length ? { sourceUrl, team } : undefined;
}

/** The saved appearance, or null when any part of its branding cannot be shown. */
export function parseSavedAppearance(value: unknown): PublicAppearance | null {
  if (!isRecord(value) || !isRecord(value.branding)) return null;
  const saved = value.branding;
  try {
    const branding = parseBranding((key) => {
      const text = saved[key];
      if (typeof text !== 'string') throw new SiteConfigError('Invalid application settings.');
      return text;
    });
    const content = parseSiteContent(value.content);
    return content ? { branding, content } : { branding };
  } catch {
    return null;
  }
}
