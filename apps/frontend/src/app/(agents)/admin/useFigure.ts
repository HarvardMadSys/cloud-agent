import type { AdminView } from './adminKept';
import { usePartRead, type PartRead } from './useAdminRead';
import { useReadPoll } from './useReadPoll';

/** Nothing beside a figure says when it was read, so one that cannot be read again is not shown. */
export const current = <T>({ data, error }: PartRead<T>): PartRead<T> => ({
  data: error === null ? data : null,
  error,
});

/** A read that is sent again every `everyMs`, and by `retry`. */
export function useFigure<T>(view: AdminView<T>, everyMs: number, onDenied: () => void) {
  const read = usePartRead(view, 0, onDenied);
  useReadPoll(read, everyMs, { everyReturn: true });
  return read;
}
