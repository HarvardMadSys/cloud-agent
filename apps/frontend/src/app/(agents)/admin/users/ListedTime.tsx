import { listTime } from '@/components/features/admin/list/listTime';
import { Time } from '../shared';
import { useListTimeWords } from './listWords';

/** A time in a list, short; its zone and UTC are on hover. */
export function ListedTime({ value }: { value: string | null | undefined }) {
  const words = useListTimeWords();
  return (
    <Time value={value} locale={words.locale}>
      {listTime(value, undefined, words)}
    </Time>
  );
}
