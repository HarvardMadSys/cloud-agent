// No type here has a field that can carry a credential back. Editing a connection and deciding a
// call are fenced by the revision that was read: a 409 means that another tab moved first.

import type { ApiSchemas } from './generated';
import { jsonRequest, requestJson, requestOk, withQuery } from './request';
import type { Sent } from './sent';

type McpTransport = ApiSchemas['Transport'];

/** `sandbox`: a command that runs inside each chat's own sandbox. */
export type McpLocation = ApiSchemas['ExecutionLocation'];

export type McpAuthKind = ApiSchemas['AuthKind'];

export type McpCapabilityKind = ApiSchemas['CapabilityKind'];

export type McpPolicy = ApiSchemas['ToolPolicy'];

/** Fills in a well-known server; never a gate on adding one. A field it does not set is absent. */
export type McpTemplateApi = ApiSchemas['TemplateView'];

/**
 * Public metadata from the official MCP Registry. The server passes each entry through as its last
 * sync stored it, so the schema leaves it free-form.
 */
export interface McpCatalogEntryApi {
  name: string;
  label: string;
  description: string;
  version: string;
  website_url: string | null;
  icon_url?: string | null;
  configurations: { label: string; json: string }[];
}

export type McpCatalogApi = Omit<ApiSchemas['CatalogResponse'], 'entries'> & {
  entries: McpCatalogEntryApi[];
};

/** `argv` is empty for a remote connection; `error_kind` is `none` when healthy. */
export type McpConnectionApi = Sent<ApiSchemas['ConnectionView']>;

export type McpConnectionsApi = Omit<Sent<ApiSchemas['ConnectionsResponse']>, 'templates'> & {
  templates: McpTemplateApi[];
};

export type McpCapabilityApi = ApiSchemas['CapabilityView'];

type McpTestResultApi = Sent<ApiSchemas['TestResult']>;

/**
 * The command is an argument vector and every secret is masked, so that the user approves what
 * would run. A secret's `target` says whether it is a header or an environment variable.
 */
export type McpImportDraftApi = ApiSchemas['ImportDraftView'];

/** `saved` is empty unless the paste was saved. */
export type McpImportPreviewApi = Sent<ApiSchemas['ImportPreview']>;

/** `redirect_uri` is the callback to register with a provider that requires an OAuth app. */
type McpAuthorizeApi = Sent<ApiSchemas['AuthorizeResponse']>;

/** Check an untrusted sign-in destination immediately before browser navigation. */
export function validateMcpAuthorizationUrl(value: string): string {
  const error = new Error('This server returned an unsafe sign-in address.');
  if (
    typeof value !== 'string' ||
    !/^https:\/\//i.test(value) ||
    /\s|\\/.test(value) ||
    Array.from(value).some((char) => char.charCodeAt(0) < 32 || char.charCodeAt(0) === 127)
  ) {
    throw error;
  }
  let url: URL;
  try {
    // No base URL: relative and protocol-relative addresses are not accepted.
    url = new URL(value);
  } catch {
    throw error;
  }
  const authority = value.slice(value.indexOf('://') + 3).split(/[/?#]/, 1)[0];
  if (
    url.protocol !== 'https:' ||
    !url.hostname ||
    !authority ||
    authority.includes('@') ||
    value.includes('#')
  ) {
    throw error;
  }
  return value;
}

/**
 * `location` `sandbox`: its calls do not pass the relay, so no policy applies.
 * `selection_pending`: the platform mapped this binding without its owner choosing; every
 * capability is allowed.
 */
export type McpBindingApi = Sent<ApiSchemas['BindingResponse']>;

type McpBindingsApi = Sent<ApiSchemas['BindingsResponse']>;

/**
 * The schema types each policy as a plain string and leaves `enabled` optional; every change sends
 * it.
 */
export type McpBindingRequest = Omit<
  ApiSchemas['McpBindingInput'],
  'enabled' | 'tools' | 'resources' | 'prompts'
> & {
  enabled: boolean;
  tools: Record<string, McpPolicy>;
  resources: Record<string, McpPolicy>;
  prompts: Record<string, McpPolicy>;
};

/** The schema leaves the kinds as plain strings and `launch` free-form. */
export type CreateMcpConnectionRequest = Omit<
  ApiSchemas['CreateConnectionRequest'],
  'transport' | 'location' | 'auth_kind' | 'launch'
> & {
  transport: McpTransport;
  location: McpLocation;
  auth_kind: McpAuthKind;
  launch?: McpLaunchRequest;
};

/** A template's program and its environment; `env` values may reference `secret://NAME`. */
type McpLaunchRequest = ApiSchemas['TemplateLaunch'] & {
  env: Record<string, string>;
  cwd?: string | null;
};

export async function listMcpConnections(): Promise<McpConnectionsApi> {
  return requestJson('/v1/agent/mcp/connections');
}

export async function listMcpCatalog(
  search = '',
  offset = 0,
  recommended = false,
): Promise<McpCatalogApi> {
  return requestJson(withQuery('/v1/agent/mcp/catalog', { search, offset, recommended }));
}

export async function createMcpConnection(
  body: CreateMcpConnectionRequest,
): Promise<McpConnectionApi> {
  return requestJson('/v1/agent/mcp/connections', jsonRequest('POST', body));
}

export async function previewMcpImport(text: string): Promise<McpImportPreviewApi> {
  return requestJson(
    '/v1/agent/mcp/connections/import',
    jsonRequest('POST', { text, save: false }),
  );
}

/** `locations` names where each draft runs, so that the save stores what the user confirmed. */
export async function saveMcpImport(
  text: string,
  locations: Record<string, McpLocation> = {},
  serverSecrets?: Record<string, Record<string, string>>,
): Promise<McpImportPreviewApi> {
  return requestJson(
    '/v1/agent/mcp/connections/import',
    jsonRequest('POST', { text, save: true, locations, server_secrets: serverSecrets }),
  );
}

// The API runs one test at a time for an account and refuses another meanwhile, so it waits here.
let lastTest: Promise<unknown> = Promise.resolve();

/** Calls no business tool; the outcome is recorded on the connection. */
export async function testMcpConnection(connectionId: number): Promise<McpTestResultApi> {
  const test = lastTest.then(() =>
    requestJson<McpTestResultApi>(`/v1/agent/mcp/connections/${connectionId}/test`, {
      method: 'POST',
    }),
  );
  lastTest = test.catch(() => undefined);
  return test;
}

/** For a pasted URL that reported that it needs authorization. */
export async function enableMcpOAuth(connection: McpConnectionApi): Promise<McpConnectionApi> {
  return requestJson(
    `/v1/agent/mcp/connections/${connection.id}`,
    jsonRequest('PATCH', {
      expected_config_revision: connection.config_revision,
      auth_kind: 'oauth',
    }),
  );
}

export async function setMcpConnectionEnabled(
  connectionId: number,
  enabled: boolean,
): Promise<McpConnectionApi> {
  return requestJson(
    `/v1/agent/mcp/connections/${connectionId}/enabled`,
    jsonRequest('PUT', { enabled }),
  );
}

/** Keeps a tombstone and clears the credential. */
export async function disconnectMcpConnection(connectionId: number): Promise<void> {
  await requestOk(`/v1/agent/mcp/connections/${connectionId}`, { method: 'DELETE' });
}

/**
 * Client credentials are sent after the platform reported `needs_client_id`; the platform owns
 * discovery, registration and PKCE.
 */
export async function authorizeMcpConnection(
  connectionId: number,
  clientId?: string,
  clientSecret?: string,
): Promise<McpAuthorizeApi> {
  return requestJson(
    `/v1/agent/mcp/connections/${connectionId}/authorize`,
    jsonRequest(
      'POST',
      clientId
        ? { client_id: clientId, ...(clientSecret ? { client_secret: clientSecret } : {}) }
        : {},
    ),
  );
}

/** Also covers a connection that no conversation uses. */
export async function getMcpConnectionCapabilities(
  connectionId: number,
): Promise<McpCapabilityApi[]> {
  return requestJson(`/v1/agent/mcp/connections/${connectionId}/capabilities`);
}

export async function getMcpThreadBindings(threadId: string): Promise<McpBindingsApi> {
  return requestJson(`/v1/agent/mcp/threads/${encodeURIComponent(threadId)}/bindings`);
}

export async function updateMcpThreadBinding(
  threadId: string,
  binding: McpBindingRequest,
): Promise<McpBindingsApi> {
  return requestJson(
    `/v1/agent/mcp/threads/${encodeURIComponent(threadId)}/bindings/${binding.connection_id}`,
    jsonRequest('PUT', binding),
  );
}
