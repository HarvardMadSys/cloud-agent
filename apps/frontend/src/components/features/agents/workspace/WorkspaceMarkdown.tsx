'use client';

import {
  createContext,
  useCallback,
  useContext,
  useMemo,
  useRef,
  type ComponentPropsWithoutRef,
  type JSX,
  type ReactNode,
} from 'react';
import { defaultUrlTransform, type Components, type ExtraProps } from 'react-markdown';
import type { PluggableList } from 'unified';

import { useT } from '@/components/providers';
import { BoundedMarkdown } from '@/components/ui/BoundedMarkdown';
import { MarkdownCode, MarkdownPre } from '@/components/ui/Markdown';
import { REMARK_PLUGINS } from '@/components/ui/markdownBlocks';
import { useNearView } from '@/lib/useNearView';
import { workspaceLinkPath } from '@/lib/workspaceLink';

import { PreviewLimit } from './WorkspaceCode';
import { looksLikeImage, useWorkspaceImage } from './WorkspaceImage';

type DocumentLinkTarget =
  | { kind: 'anchor'; fragment: string }
  | { kind: 'file'; path: string }
  | { kind: 'external'; href: string };

const SCHEME = /^[a-z][a-z\d+.-]*:/i;
const UNSAFE = /[\u0000-\u001f\u007f\\]/;

/** Decoded, without its query or fragment; null when it is no plain path. */
function linkPathPart(href: string): string | null {
  if (href !== href.trim() || UNSAFE.test(href)) return null;
  try {
    const source = decodeURIComponent(href.split(/[?#]/, 1)[0]);
    return source && !UNSAFE.test(source) ? source : null;
  } catch {
    return null;
  }
}

/**
 * A relative link's workspace path, from the folder of the document at `from` as GitHub reads it:
 * `/` starts at the repository, and `..` may not leave it. A sandbox path (`/workspace/…`) names
 * the checkout wherever the document is.
 */
export function documentLinkPath(from: string, href: string): string | null {
  // The sandbox path reader decodes the link itself, once.
  if (href.startsWith('/workspace/')) return workspaceLinkPath(href);
  const source = linkPathPart(href);
  if (source === null) return null;
  const segments = source.startsWith('/') ? [] : from.split('/').slice(0, -1);
  for (const segment of source.split('/')) {
    if (segment === '..') {
      if (segments.pop() === undefined) return null;
    } else if (segment && segment !== '.') {
      segments.push(segment);
    }
  }
  const path = segments.join('/');
  return path && path.length <= 1024 ? path : null;
}

/** What a link in the document at `from` opens: a place in it, a workspace file or a page. */
export function documentLinkTarget(from: string, href: string): DocumentLinkTarget | null {
  if (href.startsWith('#'))
    return href.length > 1 ? { kind: 'anchor', fragment: href.slice(1) } : null;
  if (href.startsWith('file:///workspace/')) {
    const path = workspaceLinkPath(href);
    return path ? { kind: 'file', path } : null;
  }
  if (SCHEME.test(href) || href.startsWith('//')) {
    const safe = defaultUrlTransform(href);
    return safe ? { kind: 'external', href: safe } : null;
  }
  const path = documentLinkPath(from, href);
  return path ? { kind: 'file', path } : null;
}

/** GitHub's anchor for a heading's text: lower case, punctuation dropped, spaces as hyphens. */
export function headingSlug(text: string): string {
  return text
    .toLowerCase()
    .replace(/[^\p{L}\p{M}\p{N}\p{Pc} -]/gu, '')
    .replace(/ /g, '-');
}

interface HastNode {
  type: string;
  tagName?: string;
  value?: string;
  properties?: Record<string, unknown>;
  children?: HastNode[];
}

const HEADING = /^h[1-6]$/;
const HTML_COMMENT = /^<!--[\s\S]*-->$/;
const HTML_LINE_BREAK = /^<br\s*\/?>$/i;

function textOf(node: HastNode): string {
  return node.type === 'text' ? (node.value ?? '') : (node.children ?? []).map(textOf).join('');
}

/**
 * Each heading gets GitHub's anchor, numbered when it repeats, as `data-slug`: an `id` could
 * collide with the page's own. An HTML comment is dropped and a `<br>` breaks its line, as on
 * GitHub. Any other HTML stays text: nothing a repository writes runs here.
 */
function rehypeWorkspaceDocument() {
  return (tree: HastNode) => {
    const seen = new Map<string, number>();
    const unique = (base: string) => {
      let slug = base;
      while (seen.has(slug)) {
        const count = (seen.get(base) ?? 0) + 1;
        seen.set(base, count);
        slug = `${base}-${count}`;
      }
      seen.set(slug, 0);
      return slug;
    };
    const visit = (node: HastNode) => {
      if (!node.children) return;
      node.children = node.children.flatMap((child): HastNode[] => {
        if (child.type === 'raw') {
          const html = (child.value ?? '').trim();
          if (HTML_COMMENT.test(html)) return [];
          if (HTML_LINE_BREAK.test(html)) {
            return [{ type: 'element', tagName: 'br', properties: {}, children: [] }];
          }
          return [child];
        }
        if (child.type === 'element' && HEADING.test(child.tagName ?? '')) {
          child.properties = { ...child.properties, dataSlug: unique(headingSlug(textOf(child))) };
        }
        visit(child);
        return [child];
      });
    };
    visit(tree);
  };
}

// One that makes an SVG element needs `SVG_NAMES_RULE` in `next.config.js` to go.
const REHYPE_PLUGINS: PluggableList = [rehypeWorkspaceDocument];

const ATTACHMENT = 'attachment:';

/**
 * The default transform, except that an explicit sandbox file link stays a link, and a notebook's
 * attachment keeps its name for `DocumentImage`, the only reader of that scheme.
 */
function documentUrl(url: string): string {
  if (url.startsWith(ATTACHMENT)) return url;
  return url.startsWith('file:///workspace/') && workspaceLinkPath(url)
    ? url
    : defaultUrlTransform(url);
}

interface DocumentLinks {
  jobId: string;
  /** The document's own path, which its relative links start from. */
  path: string;
  openFile: (path: string) => void;
  goTo: (fragment: string) => void;
  /** Pictures the document itself holds: their addresses, by name. */
  attachments?: Map<string, string>;
}

const DocumentLinksContext = createContext<DocumentLinks | null>(null);

// Set inside a rendered link, so an image there stays its label or picture and
// the link around it stays the one action.
const InsideLinkContext = createContext(false);

const LINK_CLASS = 'ui-focus-ring rounded-sm ui-link';

type Props<Tag extends keyof JSX.IntrinsicElements> = ComponentPropsWithoutRef<Tag> & ExtraProps;

function DocumentLink({ href, children, node: _node, ...attributes }: Props<'a'>) {
  const links = useContext(DocumentLinksContext);
  const target = href && links ? documentLinkTarget(links.path, href) : null;
  const content = <InsideLinkContext.Provider value={true}>{children}</InsideLinkContext.Provider>;
  if (!links || !target) return <span {...attributes}>{content}</span>;
  if (target.kind === 'anchor') {
    return (
      <a
        {...attributes}
        href={href}
        onClick={(event) => {
          event.preventDefault();
          links.goTo(target.fragment);
        }}
        className={LINK_CLASS}
      >
        {content}
      </a>
    );
  }
  if (target.kind === 'file') {
    return (
      <button
        type="button"
        id={attributes.id}
        title={target.path}
        onClick={() => links.openFile(target.path)}
        className={`${LINK_CLASS} text-left`}
      >
        {content}
      </button>
    );
  }
  return (
    <a
      {...attributes}
      href={target.href}
      target="_blank"
      rel="noopener noreferrer"
      className={LINK_CLASS}
    >
      {content}
    </a>
  );
}

/** A picture the repository holds, read through the workspace once it comes near the view. */
function RepositoryImage({
  jobId,
  path,
  src,
  alt,
  label,
}: {
  jobId: string;
  path: string;
  src: string;
  alt: string;
  label: string;
}) {
  const insideLink = useContext(InsideLinkContext);
  const place = useRef<HTMLSpanElement>(null);
  const near = useNearView(place);
  const { url, failed } = useWorkspaceImage(jobId, near ? path : null);
  if (url) {
    // A bounded authorized Blob of passive raster bytes, not a remote image.
    // eslint-disable-next-line @next/next/no-img-element
    return <img src={url} alt={alt} className="inline-block max-w-full rounded align-middle" />;
  }
  if (failed && !insideLink) return <DocumentLink href={src}>{label}</DocumentLink>;
  return (
    <span ref={place} className="text-secondary">
      {label}
    </span>
  );
}

/**
 * An image the repository holds is read through the workspace. One anywhere else is never fetched,
 * since that would tell its host who read the document and when; it is a link to itself instead,
 * as in the conversation.
 */
function DocumentImage({ src, alt }: Props<'img'>) {
  const t = useT();
  const links = useContext(DocumentLinksContext);
  const insideLink = useContext(InsideLinkContext);
  const source = typeof src === 'string' ? src : '';
  const name = alt?.trim();
  const label = name
    ? t('conversation.markdownImage', { alt: name })
    : t('conversation.markdownImageUntitled');
  const attached = source.startsWith(ATTACHMENT)
    ? links?.attachments?.get(linkPathPart(source.slice(ATTACHMENT.length)) ?? '')
    : undefined;
  if (attached) {
    // Raster bytes from the document itself.
    // eslint-disable-next-line @next/next/no-img-element
    return <img src={attached} alt={name ?? ''} className="inline-block max-w-full rounded" />;
  }
  const target = source && links ? documentLinkTarget(links.path, source) : null;
  if (links && target?.kind === 'file' && looksLikeImage(target.path)) {
    return (
      <RepositoryImage
        jobId={links.jobId}
        path={target.path}
        src={source}
        alt={name ?? ''}
        label={label}
      />
    );
  }
  if (insideLink || !source) return <span>{label}</span>;
  return <DocumentLink href={source}>{label}</DocumentLink>;
}

const HEADING_CLASS = {
  h1: 'mb-4 mt-8 border-b border-border pb-2 text-[1.85em] font-semibold leading-tight',
  h2: 'mb-4 mt-8 border-b border-border pb-1.5 text-[1.45em] font-semibold leading-tight',
  h3: 'mb-3 mt-6 text-[1.2em] font-semibold leading-snug',
  h4: 'mb-2 mt-6 text-[1em] font-semibold leading-snug',
  h5: 'mb-2 mt-5 text-[0.9em] font-semibold',
  h6: 'mb-2 mt-5 text-[0.85em] font-semibold text-secondary',
} as const;

function heading(Tag: keyof typeof HEADING_CLASS) {
  return function Heading({ node: _node, className, ...props }: Props<typeof Tag>) {
    // GFM's footnote heading arrives as `sr-only`, and keeps that.
    const own = HEADING_CLASS[Tag];
    return <Tag {...props} className={className ? `${own} ${className}` : own} />;
  };
}

function classes(own: string, given?: string): string {
  return given ? `${own} ${given}` : own;
}

// Tailwind's preflight resets element defaults and `prose` is not installed, so every element is
// styled here, after GitHub's document styles.
const COMPONENTS: Components = {
  h1: heading('h1'),
  h2: heading('h2'),
  h3: heading('h3'),
  h4: heading('h4'),
  h5: heading('h5'),
  h6: heading('h6'),
  p: ({ node: _node, ...props }) => <p {...props} className="mb-4" />,
  a: DocumentLink,
  img: DocumentImage,
  ul: ({ node: _node, className, ...props }) => (
    <ul
      {...props}
      className={classes(
        `${className?.includes('contains-task-list') ? 'list-none pl-6' : 'list-disc pl-8'} mb-4 [&_ol]:mb-0 [&_ul]:mb-0 [&_ul]:list-[circle] [&_ul_ul]:list-[square]`,
        className,
      )}
    />
  ),
  ol: ({ node: _node, className, ...props }) => (
    <ol
      {...props}
      className={classes('mb-4 list-decimal pl-8 [&_ol]:mb-0 [&_ul]:mb-0', className)}
    />
  ),
  li: ({ node: _node, className, ...props }) => (
    <li
      {...props}
      className={classes(
        'mt-1 [&>p:last-child]:mb-0 [&>p]:mb-2 [&>ul]:mt-1 [&>ol]:mt-1',
        className,
      )}
    />
  ),
  input: ({ node: _node, ...props }) => (
    <input {...props} className="mr-2 h-3.5 w-3.5 translate-y-[2px]" />
  ),
  blockquote: ({ node: _node, ...props }) => (
    <blockquote
      {...props}
      className="mb-4 border-l-4 border-border-strong px-4 text-muted [&>*:last-child]:mb-0"
    />
  ),
  hr: () => <hr className="my-6 h-px border-0 bg-border" />,
  pre: ({ children }) => (
    <MarkdownPre className="mb-4 overflow-x-auto rounded-lg border border-border bg-surface-muted px-4 py-3 font-mono text-[12.5px] leading-[1.6] text-foreground">
      {children}
    </MarkdownPre>
  ),
  code: ({ className, children }) => <MarkdownCode className={className}>{children}</MarkdownCode>,
  table: ({ node: _node, ...props }) => (
    <div className="mb-4 max-w-full overflow-x-auto">
      <table
        {...props}
        className="border-collapse text-[13px] leading-normal [&_tbody_tr:nth-child(even)]:bg-surface-muted"
      />
    </div>
  ),
  th: ({ node: _node, ...props }) => (
    <th
      {...props}
      className="border border-border bg-surface-muted px-3 py-1.5 text-left font-semibold"
    />
  ),
  td: ({ node: _node, ...props }) => (
    <td {...props} className="border border-border px-3 py-1.5 align-top" />
  ),
  section: ({ node: _node, className, ...props }) => (
    <section
      {...props}
      className={classes('mt-8 border-t border-border pt-4 text-[0.9em] text-muted', className)}
    />
  ),
};

/**
 * A link to `#anchor` moves within the document, a relative link opens that file in the workspace,
 * and any other link opens in a new tab.
 */
export function WorkspaceMarkdown({
  jobId,
  path,
  text,
  onOpenFile,
  attachments,
  className = 'mx-auto max-w-[60rem] px-6 py-5',
  truncated = false,
}: {
  jobId: string;
  path: string;
  text: string;
  onOpenFile: (path: string) => void;
  attachments?: Map<string, string>;
  /** Its place on the page. */
  className?: string;
  /** Whether `text` was cut at the preview line limit. */
  truncated?: boolean;
}): ReactNode {
  const container = useRef<HTMLDivElement | null>(null);
  const goTo = useCallback((fragment: string) => {
    let name = fragment;
    try {
      name = decodeURIComponent(fragment);
    } catch {
      // Look for it as written.
    }
    const find = (place: Element | null | undefined) => {
      const targets = Array.from(place?.querySelectorAll<HTMLElement>('[data-slug], [id]') ?? []);
      return (
        targets.find((node) => node.dataset.slug === name || node.id === name) ??
        targets.find((node) => node.dataset.slug === name.toLowerCase())
      );
    };
    // Its own text first: every cell of a notebook may have a footnote 1.
    const target =
      find(container.current) ?? find(container.current?.closest('[data-document-links]'));
    target?.scrollIntoView?.({ block: 'start' });
  }, []);
  const links = useMemo(
    () => ({ jobId, path, openFile: onOpenFile, goTo, attachments }),
    [jobId, path, onOpenFile, goTo, attachments],
  );
  // Parsing is the costly part, and only the text changes what it builds.
  const document = useMemo(
    () => (
      <BoundedMarkdown
        remarkPlugins={REMARK_PLUGINS}
        rehypePlugins={REHYPE_PLUGINS}
        components={COMPONENTS}
        urlTransform={documentUrl}
        text={text}
      />
    ),
    [text],
  );
  return (
    <DocumentLinksContext.Provider value={links}>
      {/* Relative, so what GFM positions absolutely (the footnotes' sr-only heading) cannot make
          the workspace pane overflow and scroll. */}
      <article
        ref={container}
        className={`relative break-words text-[14px] leading-[1.7] text-foreground [&>*:first-child]:mt-0 [&>*:last-child]:mb-0 [&_[data-slug]]:scroll-mt-12 [&_[id]]:scroll-mt-12 ${className}`.trimEnd()}
      >
        {document}
      </article>
      {truncated ? <PreviewLimit /> : null}
    </DocumentLinksContext.Provider>
  );
}
