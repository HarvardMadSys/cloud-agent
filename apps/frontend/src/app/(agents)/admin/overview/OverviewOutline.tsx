import { recordNames } from '../audit/recordNames';
import { DETAIL_COLUMN } from '../console';
import { Attention } from './Attention';
import { Figures } from './Figures';
import { LowerParts } from './LowerParts';
import type { OverviewReads } from './useOverview';

const UNREAD = { data: null, error: null };
const NOTHING_READ: OverviewReads = {
  queue: UNREAD,
  overview: UNREAD,
  servers: UNREAD,
  operations: UNREAD,
  pool: UNREAD,
  security: UNREAD,
  settings: UNREAD,
  audit: UNREAD,
  sandboxes: UNREAD,
  week: UNREAD,
  connections: UNREAD,
};
const NO_NAMES = { definitions: [], records: recordNames(new Map(), []) };

/** The page before anything is read: its own headings and labels over grey bars. */
export function OverviewOutline() {
  return (
    <div className={DETAIL_COLUMN}>
      <Attention items={null} unsure />
      <Figures reads={NOTHING_READ} />
      <LowerParts reads={NOTHING_READ} names={NO_NAMES} userId={null} />
    </div>
  );
}
