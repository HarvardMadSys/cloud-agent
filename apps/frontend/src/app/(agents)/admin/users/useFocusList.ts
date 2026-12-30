import { useEffect, useRef, useState } from 'react';
import { focusListStart, focusLost } from '@/components/features/admin/list/listFocus';

/**
 * Gives the focus back to the list once a dialog about ticked rows has closed: the bar that it was
 * opened from is gone with the ticks. Not where the reader has the focus somewhere already.
 */
export function useFocusList<Page>(page: Page | null, failed: boolean) {
  const title = useRef<HTMLHeadingElement>(null);
  /** The rows that the question was about: the focus waits for others, which may be none. */
  const [after, setAfter] = useState<{ page: Page | null } | null>(null);
  useEffect(() => {
    if (!after || (after.page === page && !failed)) return;
    setAfter(null);
    if (focusLost()) focusListStart(title.current);
  }, [after, page, failed]);
  return { title, focusListAfter: (rows: Page | null) => setAfter({ page: rows }) };
}
