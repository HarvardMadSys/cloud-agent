import type { SshServerApi } from '@/lib/api/sshServers';

/** A registered SSH server that has not been checked yet. */
export function sshServer(overrides: Partial<SshServerApi> = {}): SshServerApi {
  return {
    id: 'srv-1',
    name: 'gpu',
    description: '',
    address: 'gpu.example.org',
    port: 22,
    username: 'ubuntu',
    status: 'pending',
    pinned_address: null,
    host_key: null,
    scan: null,
    install_command: "printf '%s\\n' 'ssh-ed25519 AAAAkey' >> ~/.ssh/authorized_keys",
    pending_public_key: null,
    pending_install_command: null,
    last_check_error: null,
    public_key: 'ssh-ed25519 AAAAkey',
    last_check_at: null,
    last_check_message: null,
    revision: 1,
    created_at: '2026-10-15T00:00:00Z',
    updated_at: '2026-10-15T00:00:00Z',
    ...overrides,
  };
}
