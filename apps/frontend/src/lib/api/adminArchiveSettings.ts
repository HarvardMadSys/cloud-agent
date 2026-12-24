import { APIError } from '@/lib/utils/errors';

import type { ApiSchemas } from './generated';
import { getJson, jsonRequest, requestJson } from './request';
import type { Sent } from './sent';

const SANDBOX_ARCHIVE_SETTINGS = '/admin/agent/sandbox-archive-settings';

export const SANDBOX_ARCHIVE_PREFIX = 'cloud-agent/sandbox';

export type SandboxArchiveSettings = Sent<ApiSchemas['SandboxArchiveSettingsResponse']>;

/** Leaving `s3_uri` out keeps the stored destination. */
export type SandboxArchiveSettingsUpdate = ApiSchemas['SetSandboxArchiveSettingsRequest'];

/** The `error.type` of a refused bucket change: the bucket is set once. */
const ARCHIVE_BUCKET_LOCKED = 'archive_bucket_locked';

export interface ArchiveBucketRefusal {
  bucket: string;
  message: string;
  revision: number;
}

function bucketNamed(s3Uri: string): string {
  return /^s3:\/\/([^/]+)/.exec(s3Uri)?.[1] ?? s3Uri;
}

/** The refusal of a bucket change, or null for any other failure. */
export function archiveBucketRefusal(
  cause: unknown,
  update: SandboxArchiveSettingsUpdate,
): ArchiveBucketRefusal | null {
  return cause instanceof APIError && cause.code === ARCHIVE_BUCKET_LOCKED && update.s3_uri
    ? { bucket: bucketNamed(update.s3_uri), message: cause.message, revision: update.revision }
    : null;
}

export async function getSandboxArchiveSettings(
  signal?: AbortSignal,
): Promise<SandboxArchiveSettings> {
  return getJson(SANDBOX_ARCHIVE_SETTINGS, signal);
}

export async function updateSandboxArchiveSettings(
  settings: SandboxArchiveSettingsUpdate,
): Promise<SandboxArchiveSettings> {
  return requestJson(SANDBOX_ARCHIVE_SETTINGS, jsonRequest('PUT', settings));
}
