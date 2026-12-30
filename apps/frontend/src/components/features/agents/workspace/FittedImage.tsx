'use client';

// Drawn by the previews of a file and a change, which load after the page. What a task's page needs
// at once of a workspace image is in `WorkspaceImage.tsx`.

import type { ReactNode } from 'react';

import { useT } from '@/components/providers';
import { LoadingLine } from '@/components/ui/LoadingLine';

import { DrawingFrame } from './DrawingFrame';
import { basename, looksLikeImage, useWorkspaceImage } from './WorkspaceImage';

/**
 * As large as the rest of its column allows, but never larger than itself. The column must have a
 * height of its own to share out. A `drawing` is an SVG, and with `fill` it takes all the room.
 */
export function FittedImage({
  src,
  alt,
  onError,
  drawing,
}: {
  src: string;
  alt: string;
  onError?: () => void;
  drawing?: { fill: boolean };
}) {
  if (drawing)
    return (
      <div className="relative min-h-0 flex-1">
        <DrawingFrame
          url={src}
          name={alt}
          layout={drawing.fill ? 'fill' : 'fit'}
          onError={onError}
          className="absolute inset-4 h-[calc(100%-2rem)] w-[calc(100%-2rem)]"
        />
      </div>
    );
  return (
    <div className="relative min-h-0 flex-1">
      {/* Placed absolutely, the picture takes its size from this space alone. */}
      {/* The source is a bounded authorized Blob, not a remote image to optimize. */}
      {/* eslint-disable-next-line @next/next/no-img-element */}
      <img
        src={src}
        alt={alt}
        onError={onError}
        className="absolute inset-0 m-auto max-h-[calc(100%-2rem)] max-w-[calc(100%-2rem)] rounded object-contain"
      />
    </div>
  );
}

/**
 * A file past the preview bound. A full-page screenshot usually is one, and loads through the
 * image route; anything else shows `fallback`.
 */
export function LargeFilePreview({
  jobId,
  path,
  fallback,
}: {
  jobId: string;
  path: string;
  fallback: ReactNode;
}) {
  const t = useT();
  const image = looksLikeImage(path);
  const { url, failed } = useWorkspaceImage(jobId, image ? path : null);
  if (!image || failed) return <>{fallback}</>;
  if (!url) {
    return <LoadingLine className="p-4 text-sm">{t('workspaceFiles.loadingImage')}</LoadingLine>;
  }
  return <FittedImage src={url} alt={t('workspaceFiles.previewAlt', { name: basename(path) })} />;
}
