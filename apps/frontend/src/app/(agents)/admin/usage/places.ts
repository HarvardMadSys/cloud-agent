// The page's figures and its outline, laid out alike.

/**
 * What the figures are held to, what of them is not final and what has no price. The row is there without either, so
 * that a press on a user or a model moves nothing under the pointer.
 */
export const UNDER_FIGURES =
  'flex min-h-12 flex-wrap items-center gap-x-4 gap-y-1 py-2 [@media(pointer:coarse)]:min-h-[3.75rem]';

/** On a phone, what the page is held to stays in sight over the figures. */
export const KEPT_IN_SIGHT =
  'max-sm:sticky max-sm:top-0 max-sm:z-20 max-sm:-mx-4 max-sm:bg-surface max-sm:px-4';

/** Side by side where each has the room for its columns. */
export const RANKINGS =
  'mt-9 grid grid-cols-[repeat(auto-fit,minmax(min(100%,30rem),1fr))] gap-x-12 gap-y-9';
