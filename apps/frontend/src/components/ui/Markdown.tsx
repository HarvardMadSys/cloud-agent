'use client';

import { createContext, Fragment, memo, useContext, useMemo, useRef, type ReactNode } from 'react';
import { defaultUrlTransform, type Components, type Options } from 'react-markdown';

import { useT } from '@/components/providers/LocaleProvider';
import { TOKEN_CLASS } from '@/design/colors/code';
import { highlightFence } from '@/lib/codeHighlight';
import { workspaceLinkPath } from '@/lib/workspaceLink';

import { BoundedMarkdown, MarkdownBoundary } from './BoundedMarkdown';
import {
  blockPlugins,
  outlineMarkdown,
  REMARK_PLUGINS,
  type MarkdownBlock,
  type MarkdownOutline,
} from './markdownBlocks';
import { drawsSame, revealedBlocks } from './markdownReveal';

const WorkspaceLinkContext = createContext<((path: string) => void) | null>(null);

// Set inside a link, so an image there does not become a second, nested one.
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
        className="ui-focus-ring rounded-sm ui-link"
        title={path}
      >
        <InsideLinkContext.Provider value={true}>{children}</InsideLinkContext.Provider>
      </button>
    );
  }
  return (
    <a href={href} target="_blank" rel="noopener noreferrer" className="ui-link">
      <InsideLinkContext.Provider value={true}>{children}</InsideLinkContext.Provider>
    </a>
  );
}

/**
 * An image, shown as a link rather than fetched: the text is agent or repository content, so an
 * `<img>` would be a beacon to whoever chose its URL, or a request to this origin with the session
 * cookie.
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

// react-markdown does not tell `code` whether it is fenced, and an unlabelled fence has no class,
// so `pre` marks its subtree.
const FencedContext = createContext(false);

const INLINE_CODE =
  'rounded-[4px] bg-foreground/[0.08] px-[5px] py-px font-mono text-[0.85em] phone:leading-none text-foreground';

function FencedCode({ className, children }: { className?: string; children?: ReactNode }) {
  const language = /language-([\w+#.-]+)/.exec(className ?? '')?.[1];
  // Drop the newline that closed the fence.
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

export function MarkdownPre({ className, children }: { className: string; children?: ReactNode }) {
  return (
    <FencedContext.Provider value={true}>
      <pre className={className}>{children}</pre>
    </FencedContext.Provider>
  );
}

// The page's own headings come first, so `#` is an h3 here.
const HEADING = {
  h1: 'mb-2 mt-5 text-[1.35em] font-semibold leading-snug',
  h2: 'mb-2 mt-5 text-[1.2em] font-semibold leading-snug',
  h3: 'mb-1.5 mt-4 text-[1.1em] font-semibold leading-snug',
  h4: 'mb-1.5 mt-4 text-[1em] font-semibold leading-snug',
  h5: 'mb-1 mt-3 text-[0.9em] font-semibold',
  h6: 'mb-1 mt-3 text-[0.9em] font-semibold text-secondary',
};

// On a phone a table has lines between its rows only, and its first column starts where the text
// does.
const TABLE_CELL =
  'border border-border px-2.5 py-1.5 phone:border-x-0 phone:border-t-0 phone:py-2.5 phone:pl-0 phone:pr-4';

// Prose stops at `--prose-measure` where a column sets one; code and tables keep the full width.
const PROSE = 'max-w-[var(--prose-measure,none)]';
const LIST = 'space-y-1 phone:mb-3 phone:space-y-1.5 phone:pl-[22px]';

// The typography plugin is not installed, so every element is styled here.
const components: Components = {
  p: ({ children }) => <p className={`mb-2 leading-relaxed phone:mb-3 ${PROSE}`}>{children}</p>,
  a: ({ href, children }) => <MarkdownLink href={href}>{children}</MarkdownLink>,
  img: ({ src, alt }) => (
    <MarkdownImage src={typeof src === 'string' ? src : undefined} alt={alt} />
  ),
  ul: ({ children }) => <ul className={`mb-2 list-disc pl-5 ${LIST} ${PROSE}`}>{children}</ul>,
  ol: ({ children }) => <ol className={`mb-2 list-decimal pl-5 ${LIST} ${PROSE}`}>{children}</ol>,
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
      className={`mb-2 border-l-2 border-border-control pl-3 italic text-secondary ${PROSE}`}
    >
      {children}
    </blockquote>
  ),
  hr: () => <hr className="my-3 border-border" />,
  pre: ({ children }) => (
    <MarkdownPre className="mb-3 overflow-x-auto rounded-lg border border-border bg-surface-muted px-3.5 dark:bg-surface-raised py-3 font-mono text-[12px] leading-[1.6] phone:text-[13px] phone:leading-5 text-foreground">
      {children}
    </MarkdownPre>
  ),
  code: ({ className, children }) => <MarkdownCode className={className}>{children}</MarkdownCode>,
  table: ({ children }) => (
    <div data-table="" className="mb-3 max-w-full overflow-x-auto">
      <table className="border-collapse text-[13px] leading-normal phone:w-full phone:text-[15px] phone:leading-[22px] phone:tabular-nums">
        {children}
      </table>
    </div>
  ),
  th: ({ children, style }) => (
    <th
      style={style}
      className={`${TABLE_CELL} bg-surface-hover/50 text-left align-bottom font-semibold phone:bg-transparent phone:text-[13px] phone:font-medium phone:text-muted`}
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

/** Shared by whole texts and their blocks, so both render the same. */
export function markdownOptions(workspaceLinks: boolean): Options {
  return {
    remarkPlugins: REMARK_PLUGINS,
    components,
    // An image's source is only ever a link target (see MarkdownImage).
    urlTransform: (url, key) =>
      (key === 'href' || key === 'src') && workspaceLinks && workspaceLinkPath(url)
        ? url
        : defaultUrlTransform(url),
  };
}

function MarkdownSectionView({
  block,
  workspaceLinks,
}: {
  block: MarkdownBlock;
  workspaceLinks: boolean;
}) {
  return (
    <BoundedMarkdown
      {...markdownOptions(workspaceLinks)}
      remarkPlugins={blockPlugins(block)}
      text={block.source}
      // A block has its tree from `outlineMarkdown`, which checks a text before it parses it.
      checked={block.tree !== undefined}
    />
  );
}

const MarkdownSection = memo(
  MarkdownSectionView,
  (previous, next) =>
    drawsSame(previous.block, next.block) && previous.workspaceLinks === next.workspaceLinks,
);

interface MarkdownProps {
  text: string;
  /** How many of its characters are drawn so far, for an answer still being written. */
  shown?: number;
}

function MarkdownBlocks({ text, shown = text.length }: MarkdownProps) {
  const workspaceLinks = useContext(WorkspaceLinkContext) !== null;
  // A streaming answer parses only the blocks it is still writing. The outline is reused only when
  // the text extends it, so a discarded render leaves nothing wrong in the ref.
  const outline = useRef<MarkdownOutline | null>(null);
  const parsed = useMemo(() => {
    outline.current = outlineMarkdown(outline.current, text, shown);
    return outline.current;
  }, [shown, text]);
  const blocks = revealedBlocks(parsed, shown);
  return (
    <>
      {blocks.map((block, index) => (
        // The line break react-markdown puts between top-level elements.
        <Fragment key={block.key}>
          {index > 0 ? '\n' : null}
          <MarkdownSection block={block} workspaceLinks={workspaceLinks} />
        </Fragment>
      ))}
    </>
  );
}

export function Markdown(props: MarkdownProps) {
  return (
    <div
      data-markdown=""
      className="break-words text-sm leading-relaxed phone:text-[16px] [&>*:first-child]:mt-0 [&>*:last-child]:mb-0"
    >
      {/* A growing text is parsed here, before its blocks. */}
      <MarkdownBoundary text={props.text}>
        <MarkdownBlocks {...props} />
      </MarkdownBoundary>
    </div>
  );
}
