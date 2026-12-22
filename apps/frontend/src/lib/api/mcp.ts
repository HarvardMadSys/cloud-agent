// No type here has a field that can carry a credential back. Editing a connection and deciding a
// call are fenced by the revision that was read: a 409 means that another tab moved first.

import { jsonRequest, requestJson, requestOk, withQuery } from './request';

type McpTransport = 'streamable-http' | 'stdio';

/** `sandbox`: a command that runs inside each chat's own sandbox. */
export type McpLocation = 'remote' | 'sandbox';

export type McpAuthKind = 'none' | 'static' | 'oauth';

type McpConnectionStatus = 'draft' | 'active' | 'error' | 'disabled';

/** `none` is the healthy value. */
type McpConnectionErrorKind =
  | 'none'
  | 'unreachable'
  | 'blocked_target'
  | 'needs_authorization'
  | 'client_registration_required'
  | 'launch_failed'
  | 'protocol_incompatible'
  | 'partial_capabilities';

export type McpCapabilityKind = 'tool' | 'resource' | 'resource_template' | 'prompt';

export type McpPolicy = 'deny' | 'confirm' | 'allow';

export type McpInvocationStatus =
  | 'pending'
  | 'approved'
  | 'denied'
  | 'expired'
  | 'dispatching'
  | 'completed'
  | 'failed'
  | 'outcome_unknown';

/** Fills in a well-known server; never a gate on adding one. */
export interface McpTemplateApi {
  name: string;
  label: string;
  description: string;
  url: string;
  transport: McpTransport;
  auth_kind: McpAuthKind;
  notes: string[];
  documentation_url?: string;
  browser_sign_in_available?: boolean;
  location?: McpLocation;
  launch?: { command: string; args: string[] };
}

/** Public metadata from the official MCP Registry. */
export interface McpCatalogEntryApi {
  name: string;
  label: string;
  description: string;
  version: string;
  website_url: string | null;
  icon_url?: string | null;
  configurations: { label: string; json: string }[];
}

export interface McpCatalogApi {
  entries: McpCatalogEntryApi[];
  total: number;
  next_offset: number | null;
  synced_at: string | null;
  stale: boolean;
}

export interface McpConnectionApi {
  id: number;
  label: string;
  template: string | null;
  transport: McpTransport;
  location: McpLocation;
  url: string | null;
  /** Empty for a remote connection. */
  argv: string[];
  auth_kind: McpAuthKind;
  status: McpConnectionStatus;
  enabled: boolean;
  error_kind: McpConnectionErrorKind;
  error_detail: string | null;
  account_label: string | null;
  has_credential: boolean;
  secret_hint: string | null;
  config_revision: number;
  server_name: string | null;
  server_version: string | null;
  protocol_version: string | null;
  tool_count: number;
  resource_count: number;
  prompt_count: number;
}

export interface McpConnectionsApi {
  connections: McpConnectionApi[];
  templates: McpTemplateApi[];
}

export interface McpCapabilityApi {
  kind: McpCapabilityKind;
  name: string;
  description: string;
}

interface McpTestResultApi {
  ok: boolean;
  error_kind: McpConnectionErrorKind;
  message: string;
  tool_count: number;
  resource_count: number;
  prompt_count: number;
}

/** Already masked by the server. */
interface McpImportSecretApi {
  name: string;
  /** A header name or an environment variable. */
  target: string;
  value: string;
}

/**
 * The command is an argument vector and every secret is masked, so that the user approves what
 * would run.
 */
export interface McpImportDraftApi {
  label: string;
  location: McpLocation;
  url: string | null;
  argv: string[];
  env_names: string[];
  headers: string[];
  secrets: McpImportSecretApi[];
  paths: string[];
  package: { runner: string; ecosystem: string } | null;
  warnings: string[];
}

interface McpImportRejectedApi {
  name: string;
  reason: string;
}

export interface McpImportPreviewApi {
  drafts: McpImportDraftApi[];
  rejected: McpImportRejectedApi[];
}

interface McpImportSavedApi {
  saved: McpConnectionApi[];
  rejected: McpImportRejectedApi[];
}

interface McpAuthorizeApi {
  authorization_url: string | null;
  needs_client_id: boolean;
  message: string;
  /** The callback to register with a provider that requires an OAuth app. */
  redirect_uri: string | null;
}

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

export interface McpBindingApi {
  connection_id: number;
  /** `sandbox`: its calls are not held for approval. */
  location: McpLocation;
  connection_label: string;
  alias: string;
  enabled: boolean;
  /** The platform mapped this binding without its owner choosing; every capability asks first. */
  selection_pending: boolean;
  available: boolean;
  error: string | null;
  capabilities: McpCapabilityApi[];
  tools: Record<string, McpPolicy>;
  resources: Record<string, McpPolicy>;
  prompts: Record<string, McpPolicy>;
}

interface McpBindingsApi {
  bindings: McpBindingApi[];
}

export interface McpBindingRequest {
  connection_id: number;
  alias?: string;
  enabled: boolean;
  use_defaults?: boolean;
  tools: Record<string, McpPolicy>;
  resources: Record<string, McpPolicy>;
  prompts: Record<string, McpPolicy>;
}

export interface McpInvocationApi {
  id: number;
  connection_id: number;
  connection_label: string | null;
  capability_name: string;
  capability_kind: McpCapabilityKind;
  /** Null once a newer discovery replaced the catalogue the call was held under. */
  capability_description: string | null;
  /** Server-supplied hints: untrusted, display only. */
  capability_annotations: Record<string, unknown>;
  status: McpInvocationStatus;
  /** Saved by the server, whether or not this page stays open. */
  always_allow_status: 'pending' | 'applied' | 'discarded' | null;
  /** Null when the platform could not decode the stored body. */
  arguments: Record<string, unknown> | null;
  created_at: string | null;
  expires_at: string | null;
  /** For a state that can no longer be decided. */
  guidance: string;
}

export interface McpInvocationsApi {
  invocations: McpInvocationApi[];
  has_more: boolean;
  next_before_id: number | null;
}

export interface CreateMcpConnectionRequest {
  label: string;
  transport: McpTransport;
  location: McpLocation;
  url?: string;
  launch?: McpLaunchRequest;
  auth_kind: McpAuthKind;
  template?: string;
  secret?: string;
  header_name?: string;
  header_scheme?: string;
  env_secrets?: Record<string, string>;
}

/** `env` values may reference `secret://NAME`. */
interface McpLaunchRequest {
  command: string;
  args: string[];
  env: Record<string, string>;
  cwd?: string | null;
}

interface McpInvocationQuery {
  jobId?: string;
  threadId?: string;
  /** Only calls still waiting on the owner. */
  pendingOnly?: boolean;
  limit?: number;
  beforeId?: number;
  signal?: AbortSignal;
}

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
): Promise<McpImportSavedApi> {
  return requestJson(
    '/v1/agent/mcp/connections/import',
    jsonRequest('POST', { text, save: true, locations, server_secrets: serverSecrets }),
  );
}

/** Calls no business tool; the outcome is recorded on the connection. */
export async function testMcpConnection(connectionId: number): Promise<McpTestResultApi> {
  return requestJson(`/v1/agent/mcp/connections/${connectionId}/test`, { method: 'POST' });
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

export async function listMcpInvocations(query: McpInvocationQuery): Promise<McpInvocationsApi> {
  const path = withQuery('/v1/agent/mcp/invocations', {
    job_id: query.jobId,
    thread_id: query.threadId,
    pending_only: query.pendingOnly || undefined,
    limit: query.limit,
    before_id: query.beforeId,
  });
  return requestJson(path, { signal: query.signal });
}

/** A 409 means too late, not retry: the call's deadline won. */
export async function decideMcpInvocation(
  invocationId: number,
  approve: boolean,
  alwaysAllow = false,
): Promise<McpInvocationApi> {
  return requestJson(
    `/v1/agent/mcp/invocations/${invocationId}/decision`,
    jsonRequest('POST', alwaysAllow ? { approve, always_allow: true } : { approve }),
  );
}
