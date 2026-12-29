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

/** A line under a row's name, for a value whose column is gone on a phone. */
export const PHONE_LINE = 'hidden list-phone:block';
