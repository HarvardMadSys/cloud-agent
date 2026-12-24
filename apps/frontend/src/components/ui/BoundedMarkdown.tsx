import { Component, useRef, type ReactNode } from 'react';
import ReactMarkdown, { type Options } from 'react-markdown';

import { costsTooMuch } from './markdownCost';
import { nestsTooDeep } from './markdownNesting';

function PlainText({ text }: { text: string }) {
  return <pre className="whitespace-pre-wrap break-words font-sans">{text}</pre>;
}

/** Shows `text` as written when what it holds cannot be rendered, until the text changes. */
export class MarkdownBoundary extends Component<
  { text: string; children: ReactNode },
  { text: string; failed: boolean }
> {
  state = { text: this.props.text, failed: false };

  static getDerivedStateFromError() {
    return { failed: true };
  }

  static getDerivedStateFromProps({ text }: { text: string }, state: { text: string }) {
    return text === state.text ? null : { text, failed: false };
  }

  render() {
    return this.state.failed ? <PlainText text={this.props.text} /> : this.props.children;
  }
}

/**
 * Markdown from an agent or a repository. Text that nests too deeply or holds too much to render,
 * or that fails to, is shown as written, so it cannot freeze or take down the page around it.
 * `checked` says that the text is known to be within the limits.
 */
export function BoundedMarkdown({
  text,
  checked = false,
  ...options
}: Omit<Options, 'children'> & { text: string; checked?: boolean }) {
  // Once over a limit, a growing text stays over it, so it is not checked again for each piece.
  const refused = useRef<string | null>(null);
  if (refused.current === null || !text.startsWith(refused.current)) {
    refused.current = !checked && (nestsTooDeep(text) || costsTooMuch(text)) ? text : null;
  }
  if (refused.current !== null) return <PlainText text={text} />;
  return (
    <MarkdownBoundary text={text}>
      <ReactMarkdown {...options}>{text}</ReactMarkdown>
    </MarkdownBoundary>
  );
}
