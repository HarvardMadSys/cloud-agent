import { memo } from 'react';

/** A fenced block with its fences, up to the end of the text where nothing closes it. */
const FENCED = /^(`{3,})[^`\n]*\n[^]*?(?:^\1`*[ \t]*$|$(?![^]))/gm;
/** An address ends at a space, and at the full-width punctuation of Chinese and Japanese. */
const URL = /https?:\/\/[\p{L}\d[][^\s<>"`\u3000-\u303f\uff00-\uffef]*/gu;
const AFTER_URL = '?!.,:;*_~\'"]';

/** Without the marks behind an address that belong to the sentence around it. */
function addressIn(match: string): string {
  let end = match.length;
  const marks = match.includes('(') ? AFTER_URL : `${AFTER_URL})`;
  while (marks.includes(match[end - 1])) end -= 1;
  return match.slice(0, end);
}

/** `text` cut into what lies between the pieces and the pieces, which are at the odd indices. */
function cutAt(text: string, pattern: RegExp, piece = (match: string) => match): string[] {
  const parts: string[] = [];
  let from = 0;
  for (const { 0: match, index } of text.matchAll(pattern)) {
    const found = piece(match);
    parts.push(text.slice(from, index), found);
    from = index + found.length;
  }
  return [...parts, text.slice(from)];
}

function Linked({ text }: { text: string }) {
  return cutAt(text, URL, addressIn).map((part, index) =>
    index % 2 === 0 ? (
      part
    ) : (
      <a key={index} href={part} target="_blank" rel="noopener noreferrer" className="ui-link">
        {part}
      </a>
    ),
  );
}

function SentTextView({ text }: { text: string }) {
  return (
    <div
      data-sent-text=""
      className="whitespace-pre-wrap break-words text-sm leading-relaxed [unicode-bidi:plaintext] phone:text-[16px]"
    >
      {cutAt(text, FENCED).map((part, index) =>
        index % 2 === 0 ? (
          <Linked key={index} text={part} />
        ) : (
          <code key={index} className="font-mono text-[12px] phone:text-[13px]">
            {part}
          </code>
        ),
      )}
    </div>
  );
}

/**
 * What a person wrote to an agent, character for character. It is not read as Markdown, which
 * takes `__init__.py`, `2*3*4` and `&amp;` for marks and drops them. An address is a link, and a
 * fenced block has the font of code, with its fences. Each line has its own direction.
 */
export const SentText = memo(SentTextView);
