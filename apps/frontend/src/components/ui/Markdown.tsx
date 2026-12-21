'use client';

import { createContext, Fragment, memo, useContext, useMemo, useRef, type ReactNode } from 'react';
import ReactMarkdown, { defaultUrlTransform, type Components, type Options } from 'react-markdown';

import { useT } from '@/components/providers/LocaleProvider';
import { highlightFence, TOKEN_CLASS } from '@/lib/codeHighlight';
import { workspaceLinkPath } from '@/lib/workspaceLink';

import {
  blockPlugins,
  outlineMarkdown,
  REMARK_PLUGINS,
  type MarkdownBlock,
  type MarkdownOutline,
} from './markdownBlocks';

const WorkspaceLinkContext = createContext<((path: string) => void) | null>(null);

// Set inside a rendered link, so an image there does not become a second,
// nested one: `[![build](badge.svg)](https://ci)` is a single link.
const InsideLinkContext = createContext(false);

export function WorkspaceLinkProvider({
  onOpenFile,
  children,
}: {
  onOpenFile: (path: string) => void;
  children: ReactNode;
}) {
  return (
    <WorkspaceLinkContext.Provider value={onOpenFile}>{children}</WorkspaceLinkContext.Provider>
  );
}

function MarkdownLink({ href, children }: { href?: string; children?: ReactNode }) {
  const onOpenFile = useContext(WorkspaceLinkContext);
  const path = href && onOpenFile ? workspaceLinkPath(href) : null;
  if (path && onOpenFile) {
    return (
      <button
        type="button"
        onClick={() => onOpenFile(path)}
        className="ui-focus-ring rounded-sm text-accent underline underline-offset-2 hover:opacity-80"
        title={path}
      >
        <InsideLinkContext.Provider value={true}>{children}</InsideLinkContext.Provider>
      </button>
    );
  }
  return (
    <a
      href={href}
      target="_blank"
      rel="noopener noreferrer"
      className="text-crimson dark:text-crimson-light underline underline-offset-2 hover:opacity-80"
    >
      <InsideLinkContext.Provider value={true}>{children}</InsideLinkContext.Provider>
    </a>
  );
}

/**
 * An image, shown as a link to itself rather than fetched.
 *
 * Everything this renders is agent output or repository content, so an image
 * URL is someone else's choice. An `<img>` would request it the moment the
 * conversation opens — a beacon that tells whoever chose it when, from where
 * and in what browser the message was read — and a relative one would be a
 * request to this origin carrying the session cookie. So the image is named by
 * its alt text and opening it is the reader's decision: a new tab without a
 * referrer, or the workspace pane for a file reference, exactly like a link.
 * Inside a link it is only its label, and the link around it stays the action.
 */
function MarkdownImage({ src, alt }: { src?: string; alt?: string }) {
  const t = useT();
  const insideLink = useContext(InsideLinkContext);
  const name = alt?.trim();
  const label = name
    ? t('conversation.markdownImage', { alt: name })
    : t('conversation.markdownImageUntitled');
  if (insideLink || !src) return <span>{label}</span>;
  return <MarkdownLink href={src}>{label}</MarkdownLink>;
}

// react-markdown gives `code` no way to tell a fenced block from inline code
// (the `inline` prop went away in v9), so `pre` marks its subtree and `code`
// reads the mark. Sniffing `language-*` is not enough: an unlabelled fence has
// no class at all, and used to be styled as inline code — one chip per line,
// crimson on a dark block.
const FencedContext = createContext(false);

const INLINE_CODE =
  'rounded-[4px] bg-gray-950/[0.06] px-[5px] py-px font-mono text-[0.85em] text-gray-800 dark:bg-white/10 dark:text-gray-200';

function FencedCode({ className, children }: { className?: string; children?: ReactNode }) {
  const language = /language-([\w+#.-]+)/.exec(className ?? '')?.[1];
  // The text of a fence ends in the newline that closed it; drop that one so
  // the block does not finish on an empty line.
  const source = typeof children === 'string' ? children.replace(/\n$/, '') : null;
  if (source === null) return <code className={className}>{children}</code>;
  if (!language) return <code className={className}>{source}</code>;
  const lines = highlightFence(source, language);
  return (
    <code className={className}>
      {lines.map((tokens, line) => (
        <Fragment key={line}>
          {line > 0 ? '\n' : null}
          {tokens.map((token, at) =>
            token.kind === 'plain' ? (
              token.text
            ) : (
              <span key={at} className={TOKEN_CLASS[token.kind]}>
                {token.text}
              </span>
            ),
          )}
        </Fragment>
      ))}
    </code>
  );
}

/** `code` for react-markdown: highlighted inside a fence's `MarkdownPre`, a chip elsewhere. */
export function MarkdownCode({
  className,
  children,
}: {
  className?: string;
  children?: ReactNode;
}) {
  if (useContext(FencedContext)) return <FencedCode className={className}>{children}</FencedCode>;
  return <code className={INLINE_CODE}>{children}</code>;
}

/** `pre` for react-markdown: a fence, whose `MarkdownCode` is a block, not a chip. */
export function MarkdownPre({ className, children }: { className: string; children?: ReactNode }) {
  return (
    <FencedContext.Provider value={true}>
      <pre className={className}>{children}</pre>
    </FencedContext.Provider>
  );
}

// A reply's headings, a step down for each level and every one set apart from
// the body's 14px. The CSS reset draws an element left unstyled as body text,
// so `####` read as one more paragraph, and `#` and `##` shared a size. Each
// takes more room above than below, which joins it to the text it heads. The
// page's own headings come first, so `#` is an h3 here and the levels below
// keep their order. Sizes are in em of that body, as the document view's are.
const HEADING = {
  h1: 'mb-2 mt-5 text-[1.35em] font-semibold leading-snug',
  h2: 'mb-2 mt-5 text-[1.2em] font-semibold leading-snug',
  h3: 'mb-1.5 mt-4 text-[1.1em] font-semibold leading-snug',
  h4: 'mb-1.5 mt-4 text-[1em] font-semibold leading-snug',
  h5: 'mb-1 mt-3 text-[0.9em] font-semibold',
  h6: 'mb-1 mt-3 text-[0.9em] font-semibold text-muted',
};

// A table's text is 13px, a size under the body's so a wide table still fits,
// and inline code in it 11px; at 12px that code was 10px. A table is as wide
// as its columns need, as in the document view: at full width a two-column
// summary spread its columns across the whole reply. A cell keeps the
// alignment its column's delimiter row asks for, which react-markdown passes
// as an inline `text-align`; these cells used to drop it.
const TABLE_CELL = 'border border-border px-2.5 py-1.5';

// Prose stops at `--prose-measure` where a column sets one (Chat does), so a
// wide column does not stretch its lines; code and tables keep the full width.
const PROSE = 'max-w-[var(--prose-measure,none)]';

// Render each element explicitly with Tailwind utilities: the
// @tailwindcss/typography (`prose`) plugin isn't installed, so element defaults
// would otherwise be stripped by the CSS reset (flat lists, unsized headings).
const components: Components = {
  p: ({ children }) => <p className={`mb-2 leading-relaxed ${PROSE}`}>{children}</p>,
  a: ({ href, children }) => <MarkdownLink href={href}>{children}</MarkdownLink>,
  img: ({ src, alt }) => (
    <MarkdownImage src={typeof src === 'string' ? src : undefined} alt={alt} />
  ),
  ul: ({ children }) => <ul className={`mb-2 list-disc space-y-1 pl-5 ${PROSE}`}>{children}</ul>,
  ol: ({ children }) => <ol className={`mb-2 list-decimal space-y-1 pl-5 ${PROSE}`}>{children}</ol>,
  li: ({ children }) => <li className="leading-relaxed">{children}</li>,
  h1: ({ children }) => <h3 className={`${HEADING.h1} ${PROSE}`}>{children}</h3>,
  h2: ({ children }) => <h3 className={`${HEADING.h2} ${PROSE}`}>{children}</h3>,
  h3: ({ children }) => <h4 className={`${HEADING.h3} ${PROSE}`}>{children}</h4>,
  h4: ({ children }) => <h5 className={`${HEADING.h4} ${PROSE}`}>{children}</h5>,
  h5: ({ children }) => <h6 className={`${HEADING.h5} ${PROSE}`}>{children}</h6>,
  h6: ({ children }) => <h6 className={`${HEADING.h6} ${PROSE}`}>{children}</h6>,
  strong: ({ children }) => <strong className="font-semibold">{children}</strong>,
  blockquote: ({ children }) => (
    <blockquote
      className={`mb-2 border-l-2 border-gray-300 dark:border-white/15 pl-3 italic text-gray-600 dark:text-gray-400 ${PROSE}`}
    >
      {children}
    </blockquote>
  ),
  hr: () => <hr className="my-3 border-gray-200 dark:border-white/10" />,
  pre: ({ children }) => (
    <MarkdownPre className="mb-3 overflow-x-auto rounded-lg border border-gray-200 bg-gray-50 px-3.5 py-3 font-mono text-[12px] leading-[1.6] text-gray-800 dark:border-white/10 dark:bg-white/[0.04] dark:text-gray-200">
      {children}
    </MarkdownPre>
  ),
  code: ({ className, children }) => <MarkdownCode className={className}>{children}</MarkdownCode>,
  table: ({ children }) => (
    <div className="mb-3 max-w-full overflow-x-auto">
      <table className="border-collapse text-[13px] leading-normal">{children}</table>
    </div>
  ),
  th: ({ children, style }) => (
    <th
      style={style}
      className={`${TABLE_CELL} bg-surface-hover/50 text-left align-bottom font-semibold`}
    >
      {children}
    </th>
  ),
  td: ({ children, style }) => (
    <td style={style} className={`${TABLE_CELL} align-top`}>
      {children}
    </td>
  ),
};

/**
 * What every rendering of Markdown here hands react-markdown. Each block of a
 * longer text renders with it too, which is what makes the blocks together
 * render exactly what the whole text renders.
 */
export function markdownOptions(workspaceLinks: boolean): Options {
  return {
    remarkPlugins: REMARK_PLUGINS,
    components,
    // An image's source is only ever a link target (see MarkdownImage),
    // so it may name a workspace file exactly as a link may.
    urlTransform: (url, key) =>
      (key === 'href' || key === 'src') && workspaceLinks && workspaceLinkPath(url)
        ? url
        : defaultUrlTransform(url),
  };
}

/** One block of a text, from its tree when it has one, otherwise from its text. */
function MarkdownSectionView({
  block,
  workspaceLinks,
}: {
  block: MarkdownBlock;
  workspaceLinks: boolean;
}) {
  return (
    <ReactMarkdown {...markdownOptions(workspaceLinks)} remarkPlugins={blockPlugins(block)}>
      {block.source}
    </ReactMarkdown>
  );
}

// A block's tree follows from its text, so the same text renders the same.
const MarkdownSection = memo(
  MarkdownSectionView,
  (previous, next) =>
    previous.block.source === next.block.source && previous.workspaceLinks === next.workspaceLinks,
);

/** Render a Markdown string (GitHub-flavored) as styled HTML. */
export function Markdown({ text }: { text: string }) {
  const workspaceLinks = useContext(WorkspaceLinkContext) !== null;
  // Settled messages should not be parsed and highlighted again when the
  // composer or a live sibling updates, and a streaming answer parses only the
  // blocks it is still writing. Link actions still receive the current
  // workspace callback through MarkdownLink's own context subscription.
  //
  // The outline is a function of the previous one and the text, and is used
  // only when the text extends it, so a render React discards leaves nothing
  // wrong behind in the ref.
  const outline = useRef<MarkdownOutline | null>(null);
  const blocks = useMemo(() => {
    outline.current = outlineMarkdown(outline.current, text);
    return outline.current.blocks;
  }, [text]);
  // A reply that opens with a heading starts at the top, as one that opens
  // with a paragraph does: a heading's room above is for the text before it.
  return (
    <div className="break-words text-sm leading-relaxed [&>*:first-child]:mt-0 [&>*:last-child]:mb-0">
      {blocks.map((block, index) => (
        // The line break is the one react-markdown puts between top-level elements.
        <Fragment key={block.key}>
          {index > 0 ? '\n' : null}
          <MarkdownSection block={block} workspaceLinks={workspaceLinks} />
        </Fragment>
      ))}
    </div>
  );
}
