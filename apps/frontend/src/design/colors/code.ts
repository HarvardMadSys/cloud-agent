import type { TokenKind } from '@/lib/codeHighlight';

/** The inks of highlighted code. */
export const TOKEN_CLASS: Record<TokenKind, string> = {
  plain: '',
  comment: 'text-muted',
  string: 'text-indigo-600 dark:text-indigo-300',
  number: 'text-cyan-700 dark:text-cyan-300',
  keyword: 'text-purple-700 dark:text-purple-300',
  tag: 'text-rose-700 dark:text-rose-300',
  attr: 'text-amber-700 dark:text-amber-300',
};
