import { Bone } from '@/components/ui/Bone';

/**
 * The box of every setting's row, as tall while it is read, edited or refused. What a finger
 * presses in a row ends at its edges.
 */
export const SETTING_ROW_BOX =
  'grid min-h-[57px] items-center gap-x-6 border-b border-border/60 py-2 last:border-transparent [@media(pointer:coarse)]:overflow-y-clip';
/** The (i) of a row without a field, as far from the name as that of a setting. */
export const ROW_INFO = 'ml-0.5 [@media(pointer:coarse)]:-ml-2';
/**
 * With a column for a field, which goes under the name on a phone. There the (i) beside the name,
 * which is 44px for a finger, has its room between the edge of the row and the field.
 */
export const SETTING_FIELD_ROW =
  'grid-cols-[minmax(0,1fr)_320px] max-[1179px]:grid-cols-[minmax(0,1fr)_min(280px,55%)] max-[899px]:grid-cols-1 max-[899px]:gap-y-2 [@media(pointer:coarse)]:max-[899px]:gap-y-3 [@media(pointer:coarse)]:max-[899px]:pt-3';

/** Rows of settings while they are read: names and values come in one answer. */
export function SettingRowsOutline({ rows }: { rows: number }) {
  return (
    <div>
      {Array.from({ length: rows }, (_, index) => (
        <div key={index} className={`${SETTING_ROW_BOX} ${SETTING_FIELD_ROW}`}>
          <Bone className="h-2.5 w-2/5 max-[899px]:my-[5px]" />
          <Bone className="h-8 w-full" />
        </div>
      ))}
    </div>
  );
}
