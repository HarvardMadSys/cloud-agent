/** What keeps a sandbox apart from its server, by its execution profile. */
const ISOLATION: Record<string, string> = {
  'untrusted-kata-v1': 'Virtual machine (Kata)',
  'trusted-v1': 'Container',
};

export function isolationName(profile: string): string {
  return ISOLATION[profile] ?? profile;
}
