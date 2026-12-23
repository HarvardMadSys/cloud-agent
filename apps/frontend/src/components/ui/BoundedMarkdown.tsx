import { Component, type ReactNode } from 'react';
import ReactMarkdown, { type Options } from 'react-markdown';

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
 * Markdown from an agent or a repository. Text that nests too deeply to render, or that fails to,
 * is shown as written, so it cannot freeze or take down the page around it.
 */
export function BoundedMarkdown({
  text,
  ...options
}: Omit<Options, 'children'> & { text: string }) {
  if (nestsTooDeep(text)) return <PlainText text={text} />;
  return (
    <MarkdownBoundary text={text}>
      <ReactMarkdown {...options}>{text}</ReactMarkdown>
    </MarkdownBoundary>
  );
}
