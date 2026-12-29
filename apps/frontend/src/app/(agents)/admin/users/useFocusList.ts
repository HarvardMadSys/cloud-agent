import { useEffect, useRef, useState } from 'react';

/**
 * Where the focus goes once the control that had it is gone with the bar for ticked rows: to the
 * list's first tick box, or where it has none to the page's title. Not where the reader has the
 * focus somewhere already.
 */
export function useFocusList<Page>(page: Page | null, failed: boolean) {
  const title = useRef<HTMLHeadingElement>(null);
  /** With `after`, once other rows than those are read, which may be none. */
  const [asked, setAsked] = useState<{ after?: Page | null } | null>(null);
  useEffect(() => {
    if (!asked || (asked.after !== undefined && asked.after === page && !failed)) return;
    setAsked(null);
    if (document.activeElement !== null && document.activeElement !== document.body) return;
    const boxes = title.current
      ?.closest('section')
      ?.querySelector<HTMLElement>('table input[type="checkbox"]:enabled');
    (boxes ?? title.current)?.focus();
  }, [asked, page, failed]);
  return { title, focusList: (after?: Page | null) => setAsked({ after }) };
}
