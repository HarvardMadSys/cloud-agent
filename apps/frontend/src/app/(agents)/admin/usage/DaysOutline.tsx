import { Bone } from '@/components/ui/Bone';
import { Section } from '@/components/ui/Section';

import { MeasureControl } from './DailyChart';
import { RankingOutline } from './Ranking';
import { RANKINGS } from './places';

/** Of a full bar, day by day. */
const BARS = ['h-3/5', 'h-2/5', 'h-1/4', 'h-1/2', 'h-4/5', 'h-full', 'h-1/2'];

/** The control itself holds the room, as the cost does above: only the answer tells of one. */
function ControlOutline() {
  return (
    <span className="relative">
      <span className="invisible">
        <MeasureControl value="turns" cost onChange={() => {}} />
      </span>
      <Bone className="absolute inset-0 !rounded-lg" />
    </span>
  );
}

/** The days and the rankings while they are read. */
export function DaysOutline() {
  return (
    <>
      <Section title="Per day" actions={<ControlOutline />}>
        <div className="mt-6 flex h-44 items-end border-b border-border pt-6">
          {BARS.map((height, day) => (
            <span key={day} className="flex h-full flex-1 items-end justify-center">
              <Bone className={`w-3/5 max-w-14 !rounded-b-none ${height}`} />
            </span>
          ))}
        </div>
        <div className="mt-1.5 h-4" />
      </Section>
      <div className={RANKINGS}>
        <RankingOutline title="Users" noun="user" />
        <RankingOutline title="Models" noun="model" />
      </div>
    </>
  );
}
