// Inline code in a one-line preview. A row shows the words of a message or a
// to-do, not its Markdown: the backticks around a name give way to the code
// font, as they do where the whole text is drawn.

import { Fragment } from 'react';

/**
 * A code span: its marks, and its text up to the same marks. A mark without its pair, such as one
 * whose pair a preview cut, stays as written.
 */
const CODE_SPAN = /(?<!`)(`+)(?!`)([\s\S]+?)(?<!`)\1(?!`)/g;

/** The text as `InlineCode` shows it. */
export function withoutCodeMarks(text: string): string {
  return text.replace(CODE_SPAN, '$2');
}

export function InlineCode({ text }: { text: string }) {
  // Split on two groups: words, marks, code, words, and so on.
  return text.split(CODE_SPAN).map((part, index) => {
    if (index % 3 === 1) return null;
    return index % 3 === 2 ? (
      <code key={index} className="font-mono">
        {part}
      </code>
    ) : (
      <Fragment key={index}>{part}</Fragment>
    );
  });
}
