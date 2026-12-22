import { DETAIL_COLUMN, Stat, StatStrip } from '../console';
import { Bone, RowsOutline } from '../outlines';

function AreaOutline({ rows }: { rows: number }) {
  return (
    <div className="min-w-0">
      <div className="border-b border-border pb-2">
        <Bone className="my-1.5 h-3 w-32" />
      </div>
      <div className="pt-3">
        <RowsOutline rows={rows} />
      </div>
    </div>
  );
}

const AREAS = 'grid gap-x-12 gap-y-9 sm:grid-cols-2';

/** The Overview's outline, for as long as it is not known what its first block says. */
export function OverviewOutline() {
  return (
    <div className={DETAIL_COLUMN}>
      <AreaOutline rows={1} />
      <StatStrip>
        {[0, 1, 2, 3, 4, 5].map((figure) => (
          <Stat
            key={figure}
            label={<Bone className="my-1 h-3 w-24" />}
            value={<Bone className="h-6 w-12" />}
            note={<Bone className="mt-2 h-2.5 w-16" />}
          />
        ))}
      </StatStrip>
      <div className={AREAS}>
        {[1, 1, 2, 3].map((rows, area) => (
          <AreaOutline key={area} rows={rows} />
        ))}
      </div>
      <AreaOutline rows={6} />
      <AreaOutline rows={3} />
    </div>
  );
}
