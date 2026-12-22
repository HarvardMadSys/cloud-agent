import { getJson, jsonRequest, requestJson, requestOk } from './request';

const SSH = '/v1/agent/ssh-servers';

/** The fingerprint as `ssh-keygen -l` prints it. */
interface SshHostKeyApi {
  type: string;
  fingerprint: string;
}

export interface SshServerApi {
  id: string;
  name: string;
  description: string;
  address: string;
  port: number;
  username: string;
  /** `ready` once a check confirmed its host key and logged in. */
  status: 'pending' | 'ready';
  pinned_address: string | null;
  host_key: SshHostKeyApi | null;
  /** What the last check found, waiting for the owner to confirm. */
  scan: { address: string; host_keys: SshHostKeyApi[] } | null;
  install_command: string;
  /** Waiting for its first successful check. */
  pending_public_key: string | null;
  pending_install_command: string | null;
  last_check_error: string | null;
  last_check_message: string | null;
  revision: number;
}

interface SshServerListApi {
  /** False when the deployment cannot store keys. */
  configured: boolean;
  servers: SshServerApi[];
}

export interface SshServerInput {
  name: string;
  address: string;
  port: number;
  username: string;
  description: string;
}

export interface SshBindingApi {
  server_id: string;
  enabled: boolean;
}

function server(id: string, suffix = ''): string {
  return `${SSH}/${encodeURIComponent(id)}${suffix}`;
}

export async function listSshServers(): Promise<SshServerListApi> {
  return getJson(SSH);
}

export async function createSshServer(input: SshServerInput): Promise<SshServerApi> {
  return requestJson(SSH, jsonRequest('POST', input));
}

export async function updateSshServer(
  current: SshServerApi,
  changes: Partial<SshServerInput>,
): Promise<SshServerApi> {
  return requestJson(
    server(current.id),
    jsonRequest('PATCH', { revision: current.revision, ...changes }),
  );
}

/** Read the host keys for the owner to confirm. */
export async function scanSshServer(current: SshServerApi): Promise<SshServerApi> {
  return requestJson(
    server(current.id, '/scan'),
    jsonRequest('POST', { revision: current.revision }),
  );
}

/** Log in once against the confirmed host key; a pending new key replaces the old on success. */
export async function verifySshServer(
  current: SshServerApi,
  fingerprint: string,
): Promise<SshServerApi> {
  return requestJson(
    server(current.id, '/verify'),
    jsonRequest('POST', { revision: current.revision, fingerprint }),
  );
}

export async function rotateSshServerKey(current: SshServerApi): Promise<SshServerApi> {
  return requestJson(
    server(current.id, '/rotate-key'),
    jsonRequest('POST', { revision: current.revision }),
  );
}

export async function deleteSshServer(current: SshServerApi): Promise<void> {
  await requestOk(server(current.id), { method: 'DELETE' });
}

export async function getSshThreadBindings(threadId: string): Promise<SshBindingApi[]> {
  return (
    await getJson<{ bindings: SshBindingApi[] }>(
      `${SSH}/threads/${encodeURIComponent(threadId)}/bindings`,
    )
  ).bindings;
}

/** Effective at once. */
export async function replaceSshThreadBindings(
  threadId: string,
  serverIds: string[],
): Promise<SshBindingApi[]> {
  return (
    await requestJson<{ bindings: SshBindingApi[] }>(
      `${SSH}/threads/${encodeURIComponent(threadId)}/bindings`,
      jsonRequest('PUT', { server_ids: serverIds }),
    )
  ).bindings;
}
