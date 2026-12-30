'use client';

import { useEffect, useState, type ReactNode } from 'react';
import { useT } from '@/components/providers';
import { getAgentJobImage } from '@/lib/api/agents';
import { LoadingLine } from '@/components/ui/LoadingLine';

import { DrawingFrame } from './DrawingFrame';

const IMAGE_NAME = /\.(png|jpe?g|gif|webp)$/i;

/** Whether a path's name says image. The server decides from the bytes. */
export function looksLikeImage(path: string): boolean {
  return IMAGE_NAME.test(path);
}

export function basename(path: string): string {
  return path.split('/').filter(Boolean).pop() ?? path;
}

/**
 * One workspace image as an object URL, through the image route, whose bound is larger than a file
 * preview's. A null `path` reads nothing.
 */
export function useWorkspaceImage(
  jobId: string,
  path: string | null,
): { url: string | null; failed: boolean } {
  const key = path === null ? null : `${jobId}\n${path}`;
  const [state, setState] = useState<{ key: string; url: string | null; failed: boolean } | null>(
    null,
  );

  useEffect(() => {
    if (key === null || path === null) return;
    if (typeof URL.createObjectURL !== 'function') {
      setState({ key, url: null, failed: true });
      return;
    }
    const controller = new AbortController();
    let url: string | null = null;
    getAgentJobImage(jobId, path, controller.signal)
      .then((blob) => {
        if (controller.signal.aborted) return;
        url = URL.createObjectURL(blob);
        setState({ key, url, failed: false });
      })
      .catch(() => {
        if (!controller.signal.aborted) setState({ key, url: null, failed: true });
      });
    return () => {
      controller.abort();
      if (url) URL.revokeObjectURL(url);
    };
  }, [key, jobId, path]);

  const current = state?.key === key ? state : null;
  return { url: current?.url ?? null, failed: current?.failed ?? false };
}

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
