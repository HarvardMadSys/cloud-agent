import Link from 'next/link';

import { conversationHref } from '@/lib/api/adminConversations';
import type { AdminSandboxMember } from '@/lib/api/adminSandboxes';
import { AccountName } from '../accountNames';

/** The sessions that share the sandbox, each linked to its conversation. */
export function SandboxMembers({ members }: { members: AdminSandboxMember[] }) {
  return (
    <>
      <ul
        aria-label="Sandbox sessions"
        className="mt-3 divide-y divide-gray-200 dark:divide-white/10"
      >
        {members.map((member) => (
          <li key={member.thread_id} className="py-2 text-xs text-gray-500 dark:text-gray-400">
            <Link
              href={conversationHref(member.thread_id)}
              className="font-medium text-gray-900 hover:underline dark:text-gray-100"
            >
              {member.title ?? member.thread_id}
            </Link>
            <AccountName id={member.user_id} className="ml-2 inline-block max-w-56 align-bottom" />
            <span className="mt-1 block">
              Resident: {member.resident_state ?? 'unknown'} · Context:{' '}
              {member.context_status ?? 'unknown'} · Agent: {member.native_state ?? 'unknown'}
              {member.active_attempt_id ? ' · Active turn' : ''}
            </span>
          </li>
        ))}
      </ul>
      {members.length === 0 && (
        <p className="mt-3 text-xs text-gray-500 dark:text-gray-400">
          No member sessions are recorded.
        </p>
      )}
    </>
  );
}
