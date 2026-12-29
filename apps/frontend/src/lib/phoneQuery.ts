/** A phone's window, upright or on its side: `phone:` in class names, `usePhone` in code. */
export const PHONE_QUERY =
  '(max-width: 639.98px), (max-width: 959.98px) and (max-height: 479.98px)';
/** Where the task list opens over the page, not beside it: `compact:` in class names. */
export const COMPACT_QUERY = `(max-width: 767px), ${PHONE_QUERY}`;
