// The class names of the console's links and pages, in a file of their own: a page of the settings
// needs them first, and of what `console.tsx` draws nothing.

/** A page's blocks, one under another. */
export const PAGE_STACK = 'flex flex-col gap-6';

/** A link in a fact's value, a table cell or a line of text, to the page of what it names. */
export const DETAIL_LINK = 'ui-focus-ring rounded-sm text-accent hover:underline';
/** The same at the end of a section's heading, 44px under a finger without a higher heading. */
export const SECTION_LINK = `text-sm ${DETAIL_LINK} [@media(pointer:coarse)]:-my-3 [@media(pointer:coarse)]:inline-flex [@media(pointer:coarse)]:min-h-11 [@media(pointer:coarse)]:min-w-11 [@media(pointer:coarse)]:items-center [@media(pointer:coarse)]:justify-end`;
/** The same on a line of a list: 44px high under a finger. */
export const LIST_LINK = `${DETAIL_LINK} [@media(pointer:coarse)]:inline-flex [@media(pointer:coarse)]:min-h-11 [@media(pointer:coarse)]:items-center`;
/** With it, a link or a name on a line of its own is 44px high under a finger, in the same room. */
export const LINK_REACH =
  'inline-block [@media(pointer:coarse)]:-my-3.5 [@media(pointer:coarse)]:py-3.5';
/** The same at the end of a heading, where a finger gets 44px of height over it. */
export const HEAD_LINK = `text-sm ${DETAIL_LINK} [@media(pointer:coarse)]:relative [@media(pointer:coarse)]:after:absolute [@media(pointer:coarse)]:after:inset-x-0 [@media(pointer:coarse)]:after:top-1/2 [@media(pointer:coarse)]:after:h-11 [@media(pointer:coarse)]:after:-translate-y-1/2`;
/** The same, for an ID. */
export const ID_LINK = `font-mono text-xs ${DETAIL_LINK}`;
