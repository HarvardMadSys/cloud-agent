'use client';

import { useEffect, useState } from 'react';
import { getAgentJobImage } from '@/lib/api/agents';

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
