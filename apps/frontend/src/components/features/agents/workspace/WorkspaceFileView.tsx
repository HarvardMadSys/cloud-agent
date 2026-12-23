'use client';

import { useEffect, useMemo, useState } from 'react';

import { useLocale, useT } from '@/components/providers';
import { CopyButton } from '@/components/ui/CopyButton';
import { ErrorText } from '@/components/ui/ErrorText';
import { SegmentedControl } from '@/components/ui/SegmentedControl';
import type { AgentJobFileApi, AgentJobFileStatus } from '@/lib/api/agents';
import { highlightCode, TOKEN_CLASS, type CodeToken } from '@/lib/codeHighlight';
import { LOCALE_HTML_LANG } from '@/lib/i18n/locales';

import { basename, FittedImage, LargeFilePreview } from './WorkspaceImage';
import { WorkspaceMarkdown } from './WorkspaceMarkdown';
import { CHANGE_INK } from '@/components/features/agents/changeInks';

/** Rows rendered at once; the API already caps a preview at 512 KB. */
const MAX_PREVIEW_LINES = 4000;

export function statusClass(status?: AgentJobFileStatus | null): string {
  if (status === 'added') return CHANGE_INK.added;
  if (status === 'deleted') return CHANGE_INK.deleted;
  return CHANGE_INK.modified;
}

function formatFileSize(size?: number | null): string {
  if (size === undefined || size === null) return '';
  if (size < 1024) return `${size} B`;
  const kilobytes = (size / 1024).toFixed(1);
  // By the rounded value, or a size just under a megabyte reads "1024.0 KB".
  if (Number(kilobytes) < 1024) return `${kilobytes} KB`;
  return `${(size / (1024 * 1024)).toFixed(1)} MB`;
}

export type MarkdownView = 'preview' | 'source';

const MARKDOWN_NAME = /\.(?:md|markdown|mdown|mkdn?)$/i;

/** By its name, as GitHub does. */
function isMarkdownPath(path: string): boolean {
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
  const { locale, t } = useLocale();
  return (
    <p className="px-4 py-3 text-[12px] text-secondary">
      {t('workspaceFiles.previewLimited', {
        count: MAX_PREVIEW_LINES.toLocaleString(LOCALE_HTML_LANG[locale]),
      })}
    </p>
  );
}

/** Plain runs stay bare text so lines read as one string. */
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
        // A token too long to fit has to break mid-token, or the browser breaks at the indent and
        // leaves the row visibly empty.
        breakAnywhere: /\S{60,}/.test(tokens.map((token) => token.text).join('')),
      })),
    [content, path],
  );
  const shown = lines.slice(0, MAX_PREVIEW_LINES);

  return (
    <div className="py-2 font-mono text-[12px] leading-[1.7]">
      {shown.map(({ tokens, breakAnywhere }, index) => (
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

/** Keeps authorized bytes local to this pane, and releases them on navigation. */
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

/** The browser refused, or the page is served without a clipboard. */
export function NotCopied({ className }: { className: string }) {
  const t = useT();
  return (
    <ErrorText role="alert" className={`text-[12px] ${className}`}>
      {t('workspaceFiles.copyFailed')}
    </ErrorText>
  );
}

function MarkdownViewToggle({
  view,
  onChange,
}: {
  view: MarkdownView;
  onChange: (view: MarkdownView) => void;
}) {
  const t = useT();
  return (
    <SegmentedControl
      kind="pressed"
      size="sm"
      label={t('workspaceFiles.markdownView')}
      items={[
        { value: 'preview', label: t('workspaceFiles.preview') },
        { value: 'source', label: t('workspaceFiles.source') },
      ]}
      value={view}
      onChange={onChange}
    />
  );
}

function FileMeta({
  file,
  assets,
  markdownView,
  onMarkdownView,
}: {
  file: AgentJobFileApi;
  assets: FileAssets;
  markdownView: MarkdownView | null;
  onMarkdownView: (view: MarkdownView) => void;
}) {
  const t = useT();
  const [notCopied, setNotCopied] = useState<AgentJobFileApi | null>(null);
  const contents = !file.binary && !file.truncated ? file.content : null;
  return (
    <div className="sticky top-0 z-10 flex flex-wrap items-center gap-2 border-b border-gray-100 bg-surface px-4 py-1.5 text-[12px] text-secondary dark:border-white/5">
      <span>{formatFileSize(file.size)}</span>
      {file.status ? (
        <span className={`font-medium ${statusClass(file.status)}`}>{file.status}</span>
      ) : null}
      {file.truncated ? <span>{t('workspaceFiles.truncated')}</span> : null}
      <span className="ml-auto flex flex-wrap items-center justify-end gap-1">
        {markdownView ? <MarkdownViewToggle view={markdownView} onChange={onMarkdownView} /> : null}
        {contents !== null ? (
          <CopyButton
            key={file.path}
            text={contents}
            label={t('workspaceFiles.copyContents')}
            copiedLabel={t('workspaceFiles.copied')}
            said={t('workspaceFiles.contentsCopied')}
            onCopy={(copied) => setNotCopied(copied ? null : file)}
            className="ui-button ui-button-ghost ui-button-compact"
          />
        ) : null}
        {assets?.download ? (
          <a
            href={assets.download}
            download={basename(file.path)}
            className="ui-button ui-button-ghost ui-button-compact"
          >
            {t('workspaceFiles.download')}
          </a>
        ) : null}
      </span>
      {notCopied === file ? <NotCopied className="basis-full" /> : null}
    </div>
  );
}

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

/** Keeps in step with the cases `FileBody` takes first. */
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

export function FileView({
  jobId,
  file,
  markdownView,
  onMarkdownView,
  onOpenFile,
}: {
  jobId: string;
  file: AgentJobFileApi;
  markdownView: MarkdownView;
  onMarkdownView: (view: MarkdownView) => void;
  onOpenFile: (path: string) => void;
}) {
  const assets = useFileAssets(file);
  const markdown = !file.binary && file.content != null && isMarkdownPath(file.path);
  return (
    <div className={fillsPane(file, assets) ? 'flex h-full flex-col' : undefined}>
      <FileMeta
        file={file}
        assets={assets}
        markdownView={markdown ? markdownView : null}
        onMarkdownView={onMarkdownView}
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
