import Link from 'next/link';

import { conversationHref } from '@/lib/api/adminConversations';
import type { AdminSandboxMember } from '@/lib/api/adminSandboxes';
import { EmptyState } from '@/components/ui/EmptyState';

import { AccountName } from '../../accountNames';
import {
  DATA_ROW,
  DATA_TABLE,
  DATA_TD,
  DATA_TH,
  EMPTY_VALUE,
  Section,
  TABLE_SCROLL,
} from '../../console';
import { countOf } from '../../hosts/format';

/** A member's state in one of its three columns; "unknown" where none is recorded. */
function MemberState({ value }: { value: string | null | undefined }) {
  return (
    <td className={`${DATA_TD} whitespace-nowrap`}>
      {value ?? <span className={EMPTY_VALUE}>unknown</span>}
    </td>
  );
}

/** The sessions that have shared the sandbox, each linked to its conversation. */
export function MemberSessions({
  members,
  totalCount,
  truncated,
}: {
  members: AdminSandboxMember[];
  totalCount: number;
  truncated: boolean;
}) {
  return (
    <Section id="sandbox-members-heading" title={`Member sessions (${totalCount})`}>
      {truncated && (
        <p className="mb-2 text-sm leading-5 text-status-warning" role="status">
          Showing {members.length} of{' '}
          {countOf(totalCount, 'historical member session', 'historical member sessions')}. The
          complete count is retained even though this view is limited.
        </p>
      )}
      {members.length ? (
        <div
          role="region"
          aria-label="Sandbox member sessions"
          tabIndex={0}
          className={`ui-focus-ring rounded-sm ${TABLE_SCROLL}`}
        >
          <table className={`${DATA_TABLE} min-w-[640px]`}>
            <thead>
              <tr>
                <th scope="col" className={`${DATA_TH} pl-0`}>
                  Session
                </th>
                <th scope="col" className={DATA_TH}>
                  Owner
                </th>
                <th scope="col" className={DATA_TH}>
                  Resident
                </th>
                <th scope="col" className={DATA_TH}>
                  Context
                </th>
                <th scope="col" className={DATA_TH}>
                  Agent
                </th>
              </tr>
            </thead>
            <tbody>
              {members.map((member) => (
                <tr key={member.thread_id} className={DATA_ROW}>
                  <th scope="row" className={`${DATA_TD} min-w-48 pl-0 text-left font-normal`}>
                    <Link
                      href={conversationHref(member.thread_id)}
                      className="font-medium text-foreground hover:underline"
                    >
                      {member.title ?? member.thread_id}
                    </Link>
                  </th>
                  <td className={DATA_TD}>
                    <AccountName id={member.user_id} className="max-w-56" />
                  </td>
                  <MemberState value={member.resident_state} />
                  <MemberState value={member.context_status} />
                  <MemberState value={member.native_state} />
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      ) : (
        <EmptyState>No member sessions are currently attached.</EmptyState>
      )}
    </Section>
  );
}
