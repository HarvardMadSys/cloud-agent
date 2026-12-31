// Notices that a runtime adds to a model's input, such as Claude Code's `<system-reminder>`, are
// not addressed to the reader. A model sometimes repeats them, or writes ones of its own, in its
// reply. Chat never shows them. Code keeps them, since a reply may be about such a tag.

const NAME = '[a-z]+(?:-[a-z]+)*-reminder';
/** A notice with its end. */
const CLOSED = new RegExp(`<(${NAME})>[\\s\\S]*?</\\1>`, 'g');
/** A notice whose end the model never wrote goes as far as its paragraph. */
const UNCLOSED = new RegExp(`<${NAME}>[\\s\\S]*?(?=\\n[ \\t]*(?:\\n|$)|$)`, 'g');
/** An end whose start was cut off, or written by the model alone. */
const STRAY_END = new RegExp(`</${NAME}>`, 'g');

/** A fenced block, to its fence or to the end of the text. */
const FENCE =
  /^ {0,3}(`{3,}|~{3,})[^\n]*(?:\n[\s\S]*?(?:\n {0,3}\1[ \t]*(?=\n|$)|(?![\s\S]))|(?![\s\S]))/gm;
/** A code span on one line. */
const SPAN = /(`+)[^`\n][^\n]*?\1(?!`)/g;

function codeRanges(text: string): [number, number][] {
  const ranges: [number, number][] = [];
  for (const { index, 0: whole } of text.matchAll(FENCE))
    ranges.push([index, index + whole.length]);
  let from = 0;
  const prose: [number, number][] = [];
  for (const [start, end] of ranges) {
    prose.push([from, start]);
    from = end;
  }
  prose.push([from, text.length]);
  for (const [start, end] of prose) {
    for (const match of text.slice(start, end).matchAll(SPAN)) {
      ranges.push([start + match.index, start + match.index + match[0].length]);
    }
  }
  return ranges.sort((a, b) => a[0] - b[0]);
}

function withoutNotices(prose: string): string {
  const kept = prose.replace(CLOSED, '').replace(UNCLOSED, '').replace(STRAY_END, '');
  // A notice that stood alone leaves its blank lines behind.
  return kept === prose ? prose : kept.replace(/\n[ \t]*\n(?:[ \t]*\n)+/g, '\n\n');
}

/** A reply as the reader sees it: without the runtime's notices outside code. */
export function withoutReminders(text: string): string {
  if (!text.includes('-reminder>')) return text;
  let kept = '';
  let from = 0;
  for (const [start, end] of codeRanges(text)) {
    kept += withoutNotices(text.slice(from, start)) + text.slice(start, end);
    from = end;
  }
  kept += withoutNotices(text.slice(from));
  return kept === text ? text : kept.trim();
}
