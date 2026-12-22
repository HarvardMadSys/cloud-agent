'use client';

import { useEffect, useMemo, useState } from 'react';

import { useT } from '@/components/providers';
import type { AgentJobFileApi } from '@/lib/api/agents';
import { highlightCode, TOKEN_CLASS, type CodeToken } from '@/lib/codeHighlight';

import { basename, FittedImage, LargeFilePreview } from './WorkspaceImage';
import { WorkspaceMarkdown } from './WorkspaceMarkdown';
import { CHANGE_INK } from '@/components/features/agents/changeInks';

/** Rows rendered at once; the API already caps a preview at 512 KB. */
const MAX_PREVIEW_LINES = 4000;

export type FileStatus = 'added' | 'modified' | 'deleted';

export function statusClass(status?: FileStatus | null): string {
  if (status === 'added') return CHANGE_INK.added;
  if (status === 'deleted') return CHANGE_INK.deleted;
  return CHANGE_INK.modified;
}

function formatFileSize(size?: number | null): string {
  if (size === undefined || size === null) return '';
  if (size < 1024) return `${size} B`;
  if (size < 1024 * 1024) return `${(size / 1024).toFixed(1)} KB`;
  return `${(size / (1024 * 1024)).toFixed(1)} MB`;
}

/** How a Markdown file is shown: rendered as a document, or as its source. */
export type MarkdownView = 'preview' | 'source';

const MARKDOWN_NAME = /\.(?:md|markdown|mdown|mkdn?)$/i;

/** Whether the viewer renders a file as a document: by its name, as GitHub does. */
export function isMarkdownPath(path: string): boolean {
  return MARKDOWN_NAME.test(path);
}

/** The first `limit` lines of `text`, and whether that left any out. */
function firstLines(text: string, limit: number): { text: string; cut: boolean } {
  let end = -1;
  for (let line = 0; line < limit; line += 1) {
    end = text.indexOf('\n', end + 1);
    if (end < 0) return { text, cut: false };
  }
  return { text: text.slice(0, end), cut: end < text.length - 1 };
}

function PreviewLimit() {
  const t = useT();
  return (
    <p className="px-4 py-3 text-[12px] text-secondary">
      {t('workspaceFiles.previewLimited', { count: MAX_PREVIEW_LINES.toLocaleString() })}
    </p>
  );
}

/** One line of tokens; plain runs stay bare text so lines read as one string. */
function TokenLine({ tokens }: { tokens: CodeToken[] }) {
  return (
    <>
      {tokens.map((token, index) =>
        token.kind === 'plain' ? (
          token.text
        ) : (
          <span key={index} className={TOKEN_CLASS[token.kind]}>
            {token.text}
          </span>
        ),
      )}
    </>
  );
}

function CodeView({ path, content }: { path: string; content: string }) {
  const lines = useMemo(
    () =>
      highlightCode(content, path).map((tokens) => ({
        tokens,
        // A token too long to fit (a URL, a hash) has to break mid-token, or
        // the browser breaks at the indent instead and leaves the row visibly
        // empty. Ordinary lines keep wrapping on word boundaries.
        breakAnywhere: /\S{60,}/.test(tokens.map((token) => token.text).join('')),
      })),
    [content, path],
  );
  const shown = lines.slice(0, MAX_PREVIEW_LINES);

  return (
    <div className="py-2 font-mono text-[12px] leading-[1.7]">
      {shown.map(({ tokens, breakAnywhere }, index) => (
        // The line number *is* the identity here, so the index is a valid key.
        <div key={index} className="flex hover:bg-gray-50 dark:hover:bg-white/5">
          <span aria-hidden="true" className="w-12 shrink-0 select-none pr-4 text-right text-muted">
            {index + 1}
          </span>
          {/* Wrapped continuations hang under the line, as an editor would. */}
          <span
            className={`min-w-0 flex-1 whitespace-pre-wrap pl-6 pr-4 -indent-6 text-gray-700 dark:text-gray-300 ${
              breakAnywhere ? 'break-all' : 'break-words'
            }`}
          >
            {tokens.length ? <TokenLine tokens={tokens} /> : ' '}
          </span>
        </div>
      ))}
      {lines.length > shown.length ? <PreviewLimit /> : null}
    </div>
  );
}

export function PaneMessage({ children }: { children: React.ReactNode }) {
  return (
    <div className="flex h-full items-center justify-center px-6 py-16 text-center text-sm text-secondary">
      {children}
    </div>
  );
}

const PREVIEW_IMAGE_TYPES = new Set(['image/png', 'image/jpeg', 'image/gif', 'image/webp']);

/** Keep authorized bytes local to this pane, and release them on navigation. */
function useFileAssets(file: AgentJobFileApi | null) {
  const [assets, setAssets] = useState<{
    file: AgentJobFileApi;
    download: string;
    preview: string | null;
  } | null>(null);

  useEffect(() => {
    if (
      !file ||
      file.truncated ||
      file.status === 'deleted' ||
      typeof URL.createObjectURL !== 'function'
    ) {
      setAssets(null);
      return;
    }
    let body: BlobPart;
    if (file.content_base64 != null) {
      try {
        body = Uint8Array.from(atob(file.content_base64), (char) => char.charCodeAt(0));
      } catch {
        setAssets(null);
        return;
      }
    } else if (!file.binary && file.content != null) {
      body = file.content;
    } else {
      setAssets(null);
      return;
    }
    // Downloads deliberately carry no active document media type: an HTML
    // or SVG file is useful to save, but must not execute in this UI's origin.
    const download = URL.createObjectURL(new Blob([body], { type: 'application/octet-stream' }));
    const preview =
      file.content_base64 != null && file.media_type && PREVIEW_IMAGE_TYPES.has(file.media_type)
        ? URL.createObjectURL(new Blob([body], { type: file.media_type }))
        : null;
    setAssets({ file, download, preview });
    return () => {
      URL.revokeObjectURL(download);
      if (preview) URL.revokeObjectURL(preview);
    };
  }, [file]);

  return assets?.file === file ? assets : null;
}

type FileAssets = ReturnType<typeof useFileAssets>;

function ImagePreview({ path, url }: { path: string; url: string }) {
  const t = useT();
  const [failed, setFailed] = useState(false);
  return failed ? (
    <PaneMessage>{t('workspaceFiles.imageFailed')}</PaneMessage>
  ) : (
    <FittedImage
      src={url}
      alt={t('workspaceFiles.previewAlt', { name: basename(path) })}
      onError={() => setFailed(true)}
    />
  );
}

const META_ACTION =
  'rounded px-2 py-1 font-medium text-gray-600 hover:bg-gray-100 focus-visible:outline focus-visible:outline-2 focus-visible:outline-focus disabled:opacity-50 dark:text-gray-300 dark:hover:bg-white/10';

/** Rendered or source: the choice a Markdown file offers, GitHub's Preview and Code. */
function MarkdownViewToggle({
  view,
  onChange,
}: {
  view: MarkdownView;
  onChange: (view: MarkdownView) => void;
}) {
  const t = useT();
  return (
    <span
      role="group"
      aria-label={t('workspaceFiles.markdownView')}
      className="flex items-center rounded-md bg-surface-muted p-0.5 ring-1 ring-border"
    >
      {(['preview', 'source'] as const).map((option) => (
        <button
          key={option}
          type="button"
          aria-pressed={view === option}
          onClick={() => onChange(option)}
          className="rounded px-2 py-0.5 font-medium text-secondary hover:text-foreground focus-visible:outline focus-visible:outline-2 focus-visible:outline-focus aria-pressed:bg-surface aria-pressed:text-foreground aria-pressed:shadow-xs"
        >
          {t(option === 'preview' ? 'workspaceFiles.preview' : 'workspaceFiles.source')}
        </button>
      ))}
    </span>
  );
}

/** What the file is, and what can be done with it. It stays in view as the file scrolls. */
function FileMeta({
  file,
  assets,
  copying,
  markdownView,
  onMarkdownView,
  onCopy,
}: {
  file: AgentJobFileApi;
  assets: FileAssets;
  copying: boolean;
  markdownView: MarkdownView | null;
  onMarkdownView: (view: MarkdownView) => void;
  onCopy: (contents: string) => void;
}) {
  const t = useT();
  const contents = !file.binary && !file.truncated ? file.content : null;
  return (
    <div className="sticky top-0 z-10 flex flex-wrap items-center gap-2 border-b border-gray-100 bg-surface px-4 py-1.5 text-[12px] text-secondary dark:border-white/5">
      <span>{formatFileSize(file.size)}</span>
      {file.status ? (
        <span className={`font-medium ${statusClass(file.status)}`}>{file.status}</span>
      ) : null}
      {file.truncated ? <span>{t('workspaceFiles.truncated')}</span> : null}
      <span className="ml-auto flex items-center gap-1">
        {markdownView ? <MarkdownViewToggle view={markdownView} onChange={onMarkdownView} /> : null}
        {contents !== null ? (
          <button
            type="button"
            disabled={copying}
            onClick={() => onCopy(contents)}
            className={META_ACTION}
          >
            {t('workspaceFiles.copyContents')}
          </button>
        ) : null}
        {assets?.download ? (
          <a
            href={assets.download}
            download={basename(file.path)}
            className={`${META_ACTION} focus-visible:outline-offset-2`}
          >
            {t('workspaceFiles.download')}
          </a>
        ) : null}
      </span>
    </div>
  );
}

/** A Markdown file as a document, as far as the preview's line limit reaches. */
function MarkdownPreview({
  jobId,
  path,
  content,
  onOpenFile,
}: {
  jobId: string;
  path: string;
  content: string;
  onOpenFile: (path: string) => void;
}) {
  const shown = useMemo(() => firstLines(content, MAX_PREVIEW_LINES), [content]);
  return (
    <>
      <WorkspaceMarkdown jobId={jobId} path={path} text={shown.text} onOpenFile={onOpenFile} />
      {shown.cut ? <PreviewLimit /> : null}
    </>
  );
}

/**
 * Whether `FileBody` shows a picture, or a message in place of the contents,
 * rather than text. It keeps in step with the cases `FileBody` takes first.
 */
function fillsPane(file: AgentJobFileApi, assets: FileAssets): boolean {
  return (
    (file.truncated && file.content == null) || Boolean(assets?.preview) || Boolean(file.binary)
  );
}

function FileBody({
  jobId,
  file,
  assets,
  markdownView,
  onOpenFile,
}: {
  jobId: string;
  file: AgentJobFileApi;
  assets: FileAssets;
  markdownView: MarkdownView | null;
  onOpenFile: (path: string) => void;
}) {
  const t = useT();
  if (file.truncated && file.content == null) {
    return (
      <LargeFilePreview
        jobId={jobId}
        path={file.path}
        fallback={<PaneMessage>{t('workspaceFiles.tooLarge')}</PaneMessage>}
      />
    );
  }
  if (assets?.preview) {
    return <ImagePreview key={assets.preview} path={file.path} url={assets.preview} />;
  }
  if (file.binary) {
    return (
      <PaneMessage>
        {assets?.download ? t('workspaceFiles.binaryPreview') : t('workspaceFiles.binaryMissing')}
      </PaneMessage>
    );
  }
  if (markdownView === 'preview') {
    return (
      <MarkdownPreview
        jobId={jobId}
        path={file.path}
        content={file.content ?? ''}
        onOpenFile={onOpenFile}
      />
    );
  }
  return <CodeView path={file.path} content={file.content ?? ''} />;
}

/**
 * A file the workspace read: its size, state and actions above its contents as
 * code, a document, an image or a download. A Markdown file is a document
 * unless the reader asks for its source; that choice belongs to the pane, so
 * it holds from file to file and across the workspace's refreshes.
 */
export function FileView({
  jobId,
  file,
  copying,
  markdownView,
  onMarkdownView,
  onCopy,
  onOpenFile,
}: {
  jobId: string;
  file: AgentJobFileApi;
  copying: boolean;
  markdownView: MarkdownView;
  onMarkdownView: (view: MarkdownView) => void;
  onCopy: (contents: string) => void;
  onOpenFile: (path: string) => void;
}) {
  const assets = useFileAssets(file);
  const markdown = !file.binary && file.content != null && isMarkdownPath(file.path);
  return (
    // Text scrolls under the file's details, which stay in view. A picture, or
    // a message in its place, fills the rest of the pane below them instead,
    // so a picture grows with the pane, full screen included.
    <div className={fillsPane(file, assets) ? 'flex h-full flex-col' : undefined}>
      <FileMeta
        file={file}
        assets={assets}
        copying={copying}
        markdownView={markdown ? markdownView : null}
        onMarkdownView={onMarkdownView}
        onCopy={onCopy}
      />
      <FileBody
        jobId={jobId}
        file={file}
        assets={assets}
        markdownView={markdown ? markdownView : null}
        onOpenFile={onOpenFile}
      />
    </div>
  );
}
