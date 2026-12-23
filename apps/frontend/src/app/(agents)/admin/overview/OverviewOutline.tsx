import { Bone } from '@/components/ui/Bone';
import { DETAIL_COLUMN } from '../console';
import { GroupOutline } from '../outlines';
import { Stat, StatStrip } from '@/components/ui/StatStrip';

const AREAS = 'grid gap-x-12 gap-y-9 sm:grid-cols-2';

/** The Overview's outline, for as long as it is not known what its first block says. */
export function OverviewOutline() {
  return (
    <div className={DETAIL_COLUMN}>
      <GroupOutline rows={1} />
      <StatStrip>
        {[0, 1, 2, 3, 4, 5].map((figure) => (
          <Stat
            key={figure}
            label={<Bone className="my-1 h-3 w-24" />}
            value={<Bone className="my-0.5 h-6 w-12" />}
            note={<Bone className="my-[5px] h-2.5 w-16" />}
          />
        ))}
      </StatStrip>
      <div className={AREAS}>
        {[1, 1, 2, 3].map((rows, area) => (
          <GroupOutline key={area} rows={rows} />
        ))}
      </div>
      <GroupOutline rows={6} />
      <GroupOutline rows={3} />
    </div>
  );
}
