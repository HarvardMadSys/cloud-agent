import Link from 'next/link';

import type { AgentRunnerHost } from '@/lib/api/admin';

/** A server as the admin pages name it, with the host that speaks for it. */
export interface NamedHost {
  name: string;
  host: AgentRunnerHost;
}

/** 44px high under a finger: the lines of the note are that far apart there. */
const NOTE_LINK_CLASS =
  'ui-focus-ring rounded font-medium text-accent underline underline-offset-2 hover:text-accent-hover [@media(pointer:coarse)]:inline-block';

/** Points from the Servers page to the settings every server shares. */
export function ServerDefaultsNote() {
  return (
    <p className="mt-1 max-w-3xl text-[13px] leading-5 text-secondary max-sm:mt-3 [@media(pointer:coarse)]:-mb-2 [@media(pointer:coarse)]:mt-0 [@media(pointer:coarse)]:leading-[44px]">
      Settings for every server:{' '}
      <Link href="/admin/settings/sandboxes" className={NOTE_LINK_CLASS}>
        sandbox defaults
      </Link>
      ,{' '}
      <Link href="/admin/agents" className={NOTE_LINK_CLASS}>
        agent versions
      </Link>{' '}
      and{' '}
      <Link href="/admin/settings/servers" className={NOTE_LINK_CLASS}>
        compute setup
      </Link>
      .
    </p>
  );
}
