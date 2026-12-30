import { saysYear } from '../dates';

/**
 * What a list leaves out as its column gets narrower. `list-narrow` and `list-phone` are in
 * tailwind.config.ts, and measure the element that has `LIST_AREA`.
 */
export type ListFold = 'narrow' | 'phone';

export const LIST_AREA = '[container:list/inline-size]';

/** Gone from this width down. */
export const FOLDS: Record<ListFold, string> = {
  narrow: 'list-narrow:hidden',
  phone: 'list-phone:hidden',
};

/** On one line, and on as many as it needs where the list is narrow and would cut most of them. */
export const WHOLE_IN_NARROW =
  'truncate list-narrow:whitespace-normal list-narrow:[overflow-wrap:anywhere]';

/**
 * Of a row's time. One with its year may be too wide for one line, so it may take two, which are
 * together as high as `RowRoom`.
 */
export const timeWrap = (value: string) =>
  saysYear(new Date(value))
    ? 'inline-block break-keep align-top leading-[1.1875rem] [overflow-wrap:normal]'
    : 'whitespace-nowrap';

/** A line under a row's name, for a value whose column is gone on a phone. */
export const PHONE_LINE = 'hidden list-phone:block';
