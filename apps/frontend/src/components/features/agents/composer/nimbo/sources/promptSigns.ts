/*
 * What Nimbo notices in the text of a task. All of it is read in the browser, at a pause in the
 * typing, and none of it is kept or sent.
 */

/** Past this many letters a task is long, and past the second very long. */
export const LONG_AT = 1_200;
export const VERY_LONG_AT = 6_000;
/** One paste that adds this much is a big one. */
export const BIG_PASTE = 800;
/** A text this long that is deleted to nothing is a fresh start. */
export const CLEARED_FROM = 200;

/** A text of only signs is no longer than this, so a long text is never searched for them. */
const SIGNS_AT_MOST = 40;
const SIGNS_AT_LEAST = 3;
/** Punctuation, and the signs of sums and money. Letters of any language are none of these. */
const ONLY_SIGNS = /^[\p{P}\p{Sm}\p{Sc}\p{Sk}]+$/u;
/** What begins a list, a heading, a quote, a command or code: the start of a text, not a puzzle. */
const OPENS = new Set('#>-*+/~`|[({<"\'“‘「『（【《');

/** Whether `text` is nothing but signs, such as "???" or "...". */
export function isOnlySigns(text: string): boolean {
  if (text.length > SIGNS_AT_MOST) return false;
  const signs = text.replace(/\s/g, '');
  if (signs.length < SIGNS_AT_LEAST || OPENS.has(signs[0]!) || signs.includes('`')) return false;
  return ONLY_SIGNS.test(signs);
}

/** Its name as a word of its own. Beside Chinese it needs no spaces. */
const NAME = /(^|[^a-z0-9_])nimbo(?![a-z0-9_])/i;
const POLITE = /\b(please|thanks|thank you)\b/i;
/** 请 as a word of its own, and not part of 请求 or 申请. */
const POLITE_ZH = /谢谢|(^|[^申邀聘报呈])请(?![求假示愿柬帖])/;

export interface PromptWords {
  name: boolean;
  polite: boolean;
}

/** Whether `text` names Nimbo, and whether it asks kindly in the reader's language. */
export function wordsIn(text: string, locale: string): PromptWords {
  return {
    name: NAME.test(text),
    polite: POLITE.test(text) || (locale === 'zh-CN' && POLITE_ZH.test(text)),
  };
}
