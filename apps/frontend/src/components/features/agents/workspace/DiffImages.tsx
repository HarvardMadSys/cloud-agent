'use client';

import { useEffect, useState } from 'react';

import { useT } from '@/components/providers';
import { LoadingLine } from '@/components/ui/LoadingLine';
import { RetryNotice } from '@/components/ui/RetryNotice';
import { downloadAgentJobBaseFile, downloadAgentJobFile, getAgentJobImage } from '@/lib/api/agents';

import type { AgentDiffFile } from '../types';
import { diffDisplay } from './diffDisplay';
import { FittedImage } from './FittedImage';
import { svgDataUrl, svgHasWidth } from './imageData';
import { looksLikeImage } from './WorkspaceImage';

/** Where a changed picture was and is. Null on the side that has none. */
export interface ChangedPicture {
  before: string | null;
  after: string | null;
}

const isSvg = (path: string) => /\.svg$/i.test(path);

/** Null for a file that is no picture, or whose picture did not change. */
export function changedPicture(file: AgentDiffFile): ChangedPicture | null {
  if (file.symlink || !(isSvg(file.path) || looksLikeImage(file.path))) return null;
  const { lines, facts } = diffDisplay(file);
  const has = (kind: string) => facts.some((fact) => fact.kind === kind);
  if (has('typeChanged') || !(lines.length || has('binary'))) return null;
  const moved = facts.find((fact) => fact.kind === 'renamed' || fact.kind === 'copied');
  return {
    before: has('added') ? null : moved && 'from' in moved ? moved.from : file.path,
    after: has('deleted') ? null : file.path,
  };
}

type Side = 'before' | 'after';
type Shown = { url: string; drawing?: { fill: boolean } };
/** Why a picture that was read is not shown. Reading it again would not help. */
type Withheld = 'gitPanel.pictureInLfs' | 'gitPanel.pictureTooComplex';

/** What a repository holds in place of a file that Git LFS keeps elsewhere. */
const LFS_POINTER = 'version https://git-lfs.github.com/spec/v1';

async function readPicture(jobId: string, side: Side, path: string, signal: AbortSignal) {
  if (side === 'after' && !isSvg(path)) return getAgentJobImage(jobId, path, signal);
  const read = side === 'after' ? downloadAgentJobFile : downloadAgentJobBaseFile;
  return read(jobId, path, signal);
}

async function shownPicture(path: string, blob: Blob): Promise<Shown | Withheld> {
  const start = await blob.slice(0, LFS_POINTER.length).text();
  if (start === LFS_POINTER) return 'gitPanel.pictureInLfs';
  if (!isSvg(path)) return { url: URL.createObjectURL(blob) };
  const source = await blob.text();
  const url = svgDataUrl(source);
  return url ? { url, drawing: { fill: !svgHasWidth(source) } } : 'gitPanel.pictureTooComplex';
}

/** The last picture read stays until the next one is here. */
function usePicture(jobId: string, side: Side, path: string, version: string) {
  const [shown, setShown] = useState<Shown | Withheld | 'failed' | null>(null);
  const [attempt, setAttempt] = useState(0);
  useEffect(() => {
    const controller = new AbortController();
    const { signal } = controller;
    const read = async () => {
      const next = await shownPicture(path, await readPicture(jobId, side, path, signal));
      if (!signal.aborted) setShown(next);
      else if (typeof next !== 'string' && next.url.startsWith('blob:')) {
        URL.revokeObjectURL(next.url);
      }
    };
    read().catch(() => {
      if (!signal.aborted) setShown('failed');
    });
    return () => controller.abort();
  }, [attempt, jobId, path, side, version]);
  const url = shown && typeof shown !== 'string' ? shown.url : undefined;
  useEffect(
    () => () => {
      if (url?.startsWith('blob:')) URL.revokeObjectURL(url);
    },
    [url],
  );
  return {
    shown,
    fail: () => setShown('failed'),
    retry: () => {
      setShown(null);
      setAttempt((count) => count + 1);
    },
  };
}

function Picture({
  jobId,
  side,
  path,
  version,
}: {
  jobId: string;
  side: Side;
  path: string;
  version: string;
}) {
  const t = useT();
  const { shown, fail, retry } = usePicture(jobId, side, path, version);
  const name = t(side === 'before' ? 'gitPanel.pictureBefore' : 'gitPanel.pictureAfter', { path });
  return (
    <figure className="min-w-0 flex-1 basis-56">
      <figcaption className="pb-1 text-[12px] text-secondary">
        {t(side === 'before' ? 'gitPanel.before' : 'gitPanel.after')}
      </figcaption>
      <div className="flex h-64 flex-col rounded-md bg-surface-muted ring-1 ring-border">
        {shown === 'failed' ? (
          <RetryNotice
            layout="center"
            tone="quiet"
            message={t('gitPanel.pictureFailed')}
            name={t('gitPanel.retryPicture', { name })}
            onRetry={retry}
            className="m-auto p-4 text-[12px]"
          />
        ) : typeof shown === 'string' ? (
          <p className="m-auto p-4 text-center text-[12px] text-secondary">{t(shown)}</p>
        ) : shown ? (
          <FittedImage src={shown.url} alt={name} onError={fail} drawing={shown.drawing} />
        ) : (
          <LoadingLine className="m-auto text-[12px]">
            {t('workspaceFiles.loadingImage')}
          </LoadingLine>
        )}
      </div>
    </figure>
  );
}

/** A changed picture as it was and as the workspace holds it now, side by side where they fit. */
export function DiffImages({
  jobId,
  picture,
  version,
}: {
  jobId: string;
  picture: ChangedPicture;
  /** Changes whenever the workspace may hold another version of the file. */
  version: string;
}) {
  return (
    <div className="flex flex-wrap gap-3 p-4">
      {(['before', 'after'] as const).map((side) => {
        const path = picture[side];
        return path === null ? null : (
          <Picture
            key={`${side}\n${path}`}
            jobId={jobId}
            side={side}
            path={path}
            version={version}
          />
        );
      })}
    </div>
  );
}
