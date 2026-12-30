'use client';

import { useCallback, useEffect, useMemo, useRef, useState, useSyncExternalStore } from 'react';

import { useT } from '@/components/providers';
import { CopyButton } from '@/components/ui/CopyButton';
import { ErrorText } from '@/components/ui/ErrorText';
import { SegmentedControl } from '@/components/ui/SegmentedControl';
import type { AgentJobFileApi, AgentJobFileStatus } from '@/lib/api/agents';
import { fromBase64 } from '@/lib/base64';

import { filePreviewOf, type FilePreview } from './filePreview';
import { FittedImage, LargeFilePreview } from './FittedImage';
import { LargeFileDownload } from './LargeFileDownload';
import { isDownloadable, isPdf, readPdf } from './pdfFile';
import { CodeView, MAX_PREVIEW_LINES } from './WorkspaceCode';
import { basename } from './WorkspaceImage';
import { WorkspacePdf } from './WorkspacePdf';
import { lazyPanel } from '@/components/features/agents/lazyPanel';
import { CHANGE_INK } from '@/design/colors/changes';
import { buttonClass } from '@/components/ui/Button';
import { formatFileSize } from '@/lib/metricFormat';

const WorkspaceMarkdown = lazyPanel(
  () => import('./WorkspaceMarkdown').then((module) => module.WorkspaceMarkdown),
  'common.loading',
);
const WorkspaceNotebook = lazyPanel(
  () => import('./WorkspaceNotebook').then((module) => module.WorkspaceNotebook),
  'common.loading',
);
const WorkspaceTable = lazyPanel(
  () => import('./WorkspaceTable').then((module) => module.WorkspaceTable),
  'common.loading',
);

export function statusClass(status?: AgentJobFileStatus | null): string {
  if (status === 'added') return CHANGE_INK.added;
  if (status === 'deleted') return CHANGE_INK.deleted;
  return CHANGE_INK.modified;
}

/** What the reader chose for every file that can be shown both ways. */
export type FileViewMode = 'preview' | 'source';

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
        body = fromBase64(file.content_base64);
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

function ImagePreview({
  path,
  url,
  drawing,
}: {
  path: string;
  url: string;
  drawing?: { fill: boolean };
}) {
  const t = useT();
  const [failed, setFailed] = useState(false);
  return failed ? (
    <PaneMessage>{t('workspaceFiles.imageFailed')}</PaneMessage>
  ) : (
    <FittedImage
      src={url}
      alt={t('workspaceFiles.previewAlt', { name: basename(path) })}
      onError={() => setFailed(true)}
      drawing={drawing}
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

function ViewToggle({
  kind,
  view,
  onChange,
}: {
  kind: FilePreview['kind'];
  view: FileViewMode;
  onChange: (view: FileViewMode) => void;
}) {
  const t = useT();
  return (
    <SegmentedControl
      kind="pressed"
      size="sm"
      label={t(kind === 'markdown' ? 'workspaceFiles.markdownView' : 'workspaceFiles.fileView')}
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
  jobId,
  file,
  assets,
  preview,
  view,
  onView,
}: {
  jobId: string;
  file: AgentJobFileApi;
  assets: FileAssets;
  preview: FilePreview | null;
  view: FileViewMode;
  onView: (view: FileViewMode) => void;
}) {
  const t = useT();
  const [notCopied, setNotCopied] = useState<AgentJobFileApi | null>(null);
  const contents = !file.binary && !file.truncated ? file.content : null;
  return (
    <div className="sticky top-0 z-10 flex flex-wrap items-center gap-2 border-b border-border/60 bg-surface px-4 py-1.5 text-[12px] text-secondary">
      <span>{file.size == null ? null : formatFileSize(file.size)}</span>
      {file.status ? (
        <span className={`font-medium ${statusClass(file.status)}`}>{file.status}</span>
      ) : null}
      {file.truncated && !isPdf(file) ? <span>{t('workspaceFiles.truncated')}</span> : null}
      <span className="ml-auto flex flex-wrap items-center justify-end gap-1">
        {preview ? <ViewToggle kind={preview.kind} view={view} onChange={onView} /> : null}
        {contents !== null ? (
          <CopyButton
            key={file.path}
            text={contents}
            label={t('workspaceFiles.copyContents')}
            copiedLabel={t('workspaceFiles.copied')}
            said={t('workspaceFiles.contentsCopied')}
            onCopy={(copied) => setNotCopied(copied ? null : file)}
            className={buttonClass('ghost', 'compact')}
          />
        ) : null}
        {assets?.download ? (
          <a
            href={assets.download}
            download={basename(file.path)}
            className={buttonClass('ghost', 'compact')}
          >
            {t('workspaceFiles.download')}
          </a>
        ) : isDownloadable(file) ? (
          <LargeFileDownload key={file.path} jobId={jobId} path={file.path} />
        ) : null}
      </span>
      {notCopied === file ? <NotCopied className="basis-full" /> : null}
    </div>
  );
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
    <WorkspaceMarkdown
      jobId={jobId}
      path={path}
      text={shown.text}
      onOpenFile={onOpenFile}
      truncated={shown.cut}
    />
  );
}

function lazyViewerFor(preview: FilePreview | null) {
  if (preview?.kind === 'markdown') return WorkspaceMarkdown;
  if (preview?.kind === 'notebook') return WorkspaceNotebook;
  return null;
}

const subscribeNoop = () => () => {};
const alwaysLoaded = () => true;

function useViewerPending(preview: FilePreview | null): boolean {
  const viewer = lazyViewerFor(preview);
  const loaded = useSyncExternalStore(
    viewer ? viewer.subscribe : subscribeNoop,
    viewer ? viewer.isLoaded : alwaysLoaded,
    viewer ? viewer.isLoaded : alwaysLoaded,
  );
  return viewer !== null && !loaded;
}

/** Whether a Markdown or notebook preview is still waiting for its lazy viewer chunk. */
export function usePreviewViewerPending(file: AgentJobFileApi | null, view: FileViewMode): boolean {
  const preview = useMemo(
    () => (file && view === 'preview' ? filePreviewOf(file) : null),
    [file, view],
  );
  return useViewerPending(preview);
}

/** Keeps in step with the cases `FileBody` takes first. */
function fillsPane(
  file: AgentJobFileApi,
  assets: FileAssets,
  preview: FilePreview | null,
): boolean {
  return (
    (file.truncated && file.content == null) ||
    Boolean(assets?.preview) ||
    Boolean(file.binary) ||
    isPdf(file) ||
    preview?.kind === 'svg' ||
    preview?.kind === 'table'
  );
}

/** Whether the file is shown in a space of a given height, rather than as tall as it runs. */
export function needsHeight(file: AgentJobFileApi, view: FileViewMode): boolean {
  if (file.binary || file.content == null || isPdf(file)) return true;
  if (view !== 'preview') return false;
  const preview = filePreviewOf(file);
  const viewer = lazyViewerFor(preview);
  return fillsPane(file, null, preview) || (viewer !== null && !viewer.isLoaded());
}

function PreviewBody({
  jobId,
  path,
  content,
  preview,
  onOpenFile,
}: {
  jobId: string;
  path: string;
  content: string;
  preview: FilePreview;
  onOpenFile: (path: string) => void;
}) {
  if (preview.kind === 'svg')
    return <ImagePreview key={preview.url} path={path} url={preview.url} drawing={preview} />;
  if (preview.kind === 'table')
    return <WorkspaceTable key={path} name={basename(path)} table={preview.table} />;
  if (preview.kind === 'notebook')
    return (
      <WorkspaceNotebook
        key={path}
        jobId={jobId}
        path={path}
        notebook={preview.notebook}
        onOpenFile={onOpenFile}
      />
    );
  return <MarkdownPreview jobId={jobId} path={path} content={content} onOpenFile={onOpenFile} />;
}

function PdfPreview({ jobId, file }: { jobId: string; file: AgentJobFileApi }) {
  const latest = useRef(file);
  latest.current = file;
  // A file read again with the same bytes is not opened again. Without them there is no telling.
  const version = file.content_base64 ?? file.content ?? file;
  // eslint-disable-next-line react-hooks/exhaustive-deps -- `version` stands for the file
  const read = useCallback(() => readPdf(jobId, latest.current), [jobId, version]);
  return <WorkspacePdf name={basename(file.path)} read={read} />;
}

function FileBody({
  jobId,
  file,
  assets,
  preview,
  onOpenFile,
}: {
  jobId: string;
  file: AgentJobFileApi;
  assets: FileAssets;
  /** Null shows the file's text. */
  preview: FilePreview | null;
  onOpenFile: (path: string) => void;
}) {
  const t = useT();
  if (isPdf(file)) return <PdfPreview key={`${jobId}\n${file.path}`} jobId={jobId} file={file} />;
  if (file.truncated && file.content == null) {
    return (
      <LargeFilePreview
        jobId={jobId}
        path={file.path}
        fallback={
          <PaneMessage>
            {t(
              isDownloadable(file) ? 'workspaceFiles.tooLargeDownload' : 'workspaceFiles.tooLarge',
            )}
          </PaneMessage>
        }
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
  const content = file.content ?? '';
  if (!preview) return <CodeView path={file.path} content={content} />;
  return (
    <PreviewBody
      jobId={jobId}
      path={file.path}
      content={content}
      preview={preview}
      onOpenFile={onOpenFile}
    />
  );
}

export function FileView({
  jobId,
  file,
  view,
  onView,
  onOpenFile,
}: {
  jobId: string;
  file: AgentJobFileApi;
  view: FileViewMode;
  onView: (view: FileViewMode) => void;
  onOpenFile: (path: string) => void;
}) {
  const assets = useFileAssets(file);
  const preview = useMemo(() => filePreviewOf(file), [file]);
  const shown = view === 'preview' ? preview : null;
  const viewerPending = useViewerPending(shown);
  return (
    <div
      className={
        fillsPane(file, assets, shown) || viewerPending ? 'flex h-full flex-col' : undefined
      }
    >
      <FileMeta
        jobId={jobId}
        file={file}
        assets={assets}
        preview={preview}
        view={view}
        onView={onView}
      />
      <FileBody jobId={jobId} file={file} assets={assets} preview={shown} onOpenFile={onOpenFile} />
    </div>
  );
}
