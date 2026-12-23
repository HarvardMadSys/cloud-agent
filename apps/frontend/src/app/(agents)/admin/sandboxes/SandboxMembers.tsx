import Link from 'next/link';

import { conversationHref } from '@/lib/api/adminConversations';
import type { AdminSandboxMember } from '@/lib/api/adminSandboxes';
import { EmptyState } from '@/components/ui/EmptyState';
import { AccountName } from '../accountNames';

/** The sessions that share the sandbox, each linked to its conversation. */
export function SandboxMembers({ members }: { members: AdminSandboxMember[] }) {
  return (
    <>
      <ul aria-label="Sandbox sessions" className="divide-y divide-border/60">
        {members.map((member) => (
          <li key={member.thread_id} className="py-2.5 text-xs leading-5 text-secondary first:pt-0">
            <Link
              href={conversationHref(member.thread_id)}
              className="font-medium text-foreground hover:underline"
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
        <EmptyState className="text-xs">No member sessions are recorded.</EmptyState>
      )}
    </>
  );
}
