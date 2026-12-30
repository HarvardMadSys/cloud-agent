import { listTime } from '@/components/features/admin/dates';
import { PHONE_LINE, timeWrap } from '@/components/features/admin/list/listFolds';
import { RowLine, RowName, type ListColumn } from '@/components/features/admin/list/ListTable';
import type { AdminAuditLogEntry } from '@/lib/api/admin';

import { Time } from '../shared';
import { AuditActor } from './AuditActor';
import { AuditResult, plainlyDone } from './AuditResult';
import type { NamedSetting } from './changes';
import { ComingName } from './ComingName';
import { describeRow } from './describe';
import { isNamedByIt, waitsForName, waitsInWords } from './entryNames';
import type { RecordNames } from './recordNames';

/**
 * What an account's name takes on to be 44px high under a finger, out of the room its row has
 * anyway: beside the name of the row, two lines under it, or right under it.
 */
const AROUND =
  '[@media(pointer:coarse)]:-mb-3.5 [@media(pointer:coarse)]:-mt-2.5 [@media(pointer:coarse)]:pb-3.5 [@media(pointer:coarse)]:pt-2.5';
const UP =
  '[@media(pointer:coarse)]:-mb-2.5 [@media(pointer:coarse)]:-mt-[1.125rem] [@media(pointer:coarse)]:pb-2.5 [@media(pointer:coarse)]:pt-[1.125rem]';

const DOWN =
  '[@media(pointer:coarse)]:-mb-5 [@media(pointer:coarse)]:-mt-2 [@media(pointer:coarse)]:pb-5 [@media(pointer:coarse)]:pt-2';

/** The columns of the Audit log. Keep what this answers: every row is drawn again with another. */
export function auditColumns({
  definitions,
  names,
  userId,
  onOpen,
}: {
  definitions: NamedSetting[];
  names: RecordNames;
  userId: string | null;
  onOpen: (entry: AdminAuditLogEntry) => void;
}): ListColumn<AdminAuditLogEntry>[] {
  return [
    {
      key: 'what',
      label: 'What',
      bones: ['w-44', 'w-24'],
      cell: (entry) => {
        const { what, target, values } = describeRow(entry, definitions, names);
        const detail = [target, values.join(', ')].filter(Boolean).join(' · ');
        const waits = waitsForName(entry, names);
        return (
          <>
            <RowName onOpen={() => onOpen(entry)}>
              {isNamedByIt(entry) ? (
                // One line, as its outline is.
                <span title={waits ? undefined : what} className="block truncate">
                  <ComingName coming={waits} className="w-44">
                    {what}
                  </ComingName>
                </span>
              ) : (
                <ComingName coming={waitsInWords(what, entry, names)} className="w-44" keepsLines>
                  {what}
                </ComingName>
              )}
            </RowName>
            {plainlyDone(entry) ? null : (
              <RowLine>
                <AuditResult entry={entry} />
              </RowLine>
            )}
            {detail ? (
              <RowLine className="truncate">
                <span title={waits ? undefined : detail}>
                  <ComingName coming={waits} className="w-24">
                    {detail}
                  </ComingName>
                </span>
              </RowLine>
            ) : null}
            <RowLine className={PHONE_LINE}>
              <AuditActor
                actor={entry}
                currentUserId={userId}
                lines
                reach={detail || !plainlyDone(entry) ? UP : DOWN}
              />
            </RowLine>
          </>
        );
      },
    },
    {
      key: 'by',
      label: 'By',
      folds: 'phone',
      width: 'w-[19%] list-narrow:w-[23%]',
      bones: ['w-28'],
      cell: (entry) => <AuditActor actor={entry} currentUserId={userId} lines reach={AROUND} />,
    },
    {
      key: 'note',
      label: 'Note',
      folds: 'phone',
      width: 'w-[30%] list-narrow:w-[18%]',
      bones: ['w-20'],
      cell: (entry) => <span className="line-clamp-2 text-secondary">{entry.reason}</span>,
    },
    {
      key: 'when',
      label: 'When',
      end: true,
      width: 'w-40 list-phone:w-32',
      bones: ['w-24'],
      cell: (entry) => (
        <Time value={entry.created_at} className={`${timeWrap(entry.created_at)} text-muted`}>
          {listTime(entry.created_at)}
        </Time>
      ),
    },
  ];
}
