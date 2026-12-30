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

// Set inside a block whose direction its text decides, for what the block holds to follow it.
const DirectedContext = createContext(false);

// A text inside such a block, as an item or a cell: its words run in its own direction, and it
// stands on the side of the block's bullets, rule or columns.
const INNER_TEXT = 'text-left [&:dir(rtl)]:text-right [unicode-bidi:plaintext]';

/**
 * A block that is laid out in the direction of its first letter outside code, right to left for
 * Arabic. A list, a quote and a table are one block each, so that their bullets, rule and columns
 * are on the side where their text starts.
 */
function Block({
  as: Tag,
  className,
  children,
  ...props
}: {
  as: 'p' | 'ul' | 'ol' | 'h3' | 'h4' | 'h5' | 'h6' | 'blockquote' | 'div';
  className: string;
  children?: ReactNode;
}) {
  const inner = useContext(DirectedContext);
  return (
    <Tag
      dir={inner ? undefined : 'auto'}
      className={inner ? `${className} ${INNER_TEXT}` : className}
      {...props}
    >
      <DirectedContext.Provider value={true}>{children}</DirectedContext.Provider>
    </Tag>
  );
}

/** The mark of a task, which an answer cannot change. The task's text follows it. */
function TaskMark({ checked }: { checked?: boolean }) {
  const t = useT();
  return (
    <input
      type="checkbox"
      checked={checked}
      disabled
      aria-label={t('conversation.markdownTaskDone')}
      className="me-1.5 !h-3.5 !w-3.5 translate-y-[2px]"
    />
  );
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

/** Code reads left to right, whatever the text around it does. */
export function MarkdownCode({
  className,
  children,
}: {
  className?: string;
  children?: ReactNode;
}) {
  if (useContext(FencedContext)) return <FencedCode className={className}>{children}</FencedCode>;
  return (
    <code dir="ltr" className={INLINE_CODE}>
      {children}
    </code>
  );
}

export function MarkdownPre({ className, children }: { className: string; children?: ReactNode }) {
  return (
    <FencedContext.Provider value={true}>
      <pre dir="ltr" className={className}>
        {children}
      </pre>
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
  'border border-border px-2.5 py-1.5 phone:border-x-0 phone:border-t-0 phone:py-2.5 phone:ps-0 phone:pe-4';

// Prose stops at `--prose-measure` where a column sets one; code and tables keep the full width.
const PROSE = 'max-w-[var(--prose-measure,none)]';
const LIST = 'space-y-1 phone:mb-3 phone:space-y-1.5 phone:ps-[22px]';

// The typography plugin is not installed, so every element is styled here.
const components: Components = {
  p: ({ children }) => (
    <Block as="p" className={`mb-2 leading-relaxed phone:mb-3 ${PROSE}`}>
      {children}
    </Block>
  ),
  a: ({ href, children }) => <MarkdownLink href={href}>{children}</MarkdownLink>,
  img: ({ src, alt }) => (
    <MarkdownImage src={typeof src === 'string' ? src : undefined} alt={alt} />
  ),
  ul: ({ children }) => (
    <Block as="ul" className={`mb-2 list-disc ps-5 ${LIST} ${PROSE}`}>
      {children}
    </Block>
  ),
  ol: ({ children }) => (
    <Block as="ol" className={`mb-2 list-decimal ps-5 ${LIST} ${PROSE}`}>
      {children}
    </Block>
  ),
  // The checkbox of a task stands for its bullet. A numbered task keeps its number.
  li: ({ className, children }) => (
    <li
      className={`leading-relaxed ${INNER_TEXT} ${className?.includes('task-list-item') ? '[ul>&]:list-none' : ''}`}
    >
      {children}
    </li>
  ),
  input: ({ checked }) => <TaskMark checked={checked} />,
  h1: ({ children }) => (
    <Block as="h3" className={`${HEADING.h1} ${PROSE}`}>
      {children}
    </Block>
  ),
  h2: ({ children }) => (
    <Block as="h3" className={`${HEADING.h2} ${PROSE}`}>
      {children}
    </Block>
  ),
  h3: ({ children }) => (
    <Block as="h4" className={`${HEADING.h3} ${PROSE}`}>
      {children}
    </Block>
  ),
  h4: ({ children }) => (
    <Block as="h5" className={`${HEADING.h4} ${PROSE}`}>
      {children}
    </Block>
  ),
  h5: ({ children }) => (
    <Block as="h6" className={`${HEADING.h5} ${PROSE}`}>
      {children}
    </Block>
  ),
  h6: ({ children }) => (
    <Block as="h6" className={`${HEADING.h6} ${PROSE}`}>
      {children}
    </Block>
  ),
  strong: ({ children }) => <strong className="font-semibold">{children}</strong>,
  blockquote: ({ children }) => (
    <Block
      as="blockquote"
      className={`mb-2 border-s-2 border-border-control ps-3 italic text-secondary ${PROSE}`}
    >
      {children}
    </Block>
  ),
  hr: () => <hr className="my-3 border-border" />,
  pre: ({ children }) => (
    <MarkdownPre className="mb-3 overflow-x-auto rounded-lg border border-border bg-surface-muted px-3.5 dark:bg-surface-raised py-3 font-mono text-[12px] leading-[1.6] phone:text-[13px] phone:leading-5 text-left text-foreground">
      {children}
    </MarkdownPre>
  ),
  code: ({ className, children }) => <MarkdownCode className={className}>{children}</MarkdownCode>,
  table: ({ children }) => (
    <Block as="div" data-table="" className="mb-3 max-w-full overflow-x-auto">
      <table className="border-collapse text-[13px] leading-normal phone:w-full phone:text-[15px] phone:leading-[22px] phone:tabular-nums">
        {children}
      </table>
    </Block>
  ),
  th: ({ children, style }) => (
    <th
      style={style}
      className={`${TABLE_CELL} ${INNER_TEXT} bg-surface-hover/50 align-bottom font-semibold phone:bg-transparent phone:text-[13px] phone:font-medium phone:text-muted`}
    >
      {children}
    </th>
  ),
  td: ({ children, style }) => (
    <td style={style} className={`${TABLE_CELL} ${INNER_TEXT} align-top`}>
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
