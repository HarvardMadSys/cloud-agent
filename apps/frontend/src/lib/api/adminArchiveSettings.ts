import { config } from '@/config/env';
import { APIError } from '@/lib/utils/errors';

import { fetchWithAuth, jsonOrThrow } from './client';

const SANDBOX_ARCHIVE_SETTINGS = '/admin/agent/sandbox-archive-settings';

/** Every archive key starts with this prefix. Only the bucket is a setting. */
export const SANDBOX_ARCHIVE_PREFIX = 'cloud-agent/sandbox';

/** Deployment-wide archive settings stored by the control plane. */
export interface SandboxArchiveSettings {
  enabled: boolean;
  s3_uri: string;
  region: string;
  kms_key_arn: string;
  expected_bucket_owner: string;
  aws_access_key_id: string;
  aws_secret_access_key_configured: boolean;
  max_archive_bytes: number;
  multipart_threshold_bytes: number;
  multipart_part_bytes: number;
  revision: number;
  updated_at: string | null;
  /** Clean stops also store a restorable checkpoint. On by default with archives. */
  checkpoints_enabled: boolean;
}

/**
 * `s3_uri` is `s3://<bucket>/cloud-agent/sandbox`: the bucket is a setting,
 * the prefix is not. Leaving it out keeps the stored destination. `revision`
 * makes replacement of the related fields atomic.
 */
export interface SandboxArchiveSettingsUpdate {
  enabled: boolean;
  s3_uri?: string;
  region: string;
  kms_key_arn: string;
  expected_bucket_owner: string;
  aws_access_key_id: string;
  aws_secret_access_key: string;
  max_archive_bytes: number;
  multipart_threshold_bytes: number;
  multipart_part_bytes: number;
  revision: number;
  checkpoints_enabled: boolean;
}

/** The `error.type` of a refused bucket change: the bucket is set once. */
export const ARCHIVE_BUCKET_LOCKED = 'archive_bucket_locked';

/**
 * A bucket change the control plane refused: the bucket the update named, the
 * server's reason, and the settings revision the update was made against.
 */
export interface ArchiveBucketRefusal {
  bucket: string;
  message: string;
  revision: number;
}

/** The bucket an `s3://<bucket>/...` destination names, however the rest is spelled. */
function bucketNamed(s3Uri: string): string {
  return /^s3:\/\/([^/]+)/.exec(s3Uri)?.[1] ?? s3Uri;
}

/**
 * The refusal a failed save carries when the bucket change itself was refused,
 * or `null` for any other failure. The message is the server's, shown as sent.
 */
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
  const response = await fetchWithAuth(config.apiBase, SANDBOX_ARCHIVE_SETTINGS, {
    signal,
    cache: 'no-store',
  });
  return jsonOrThrow<SandboxArchiveSettings>(response);
}

export async function updateSandboxArchiveSettings(
  settings: SandboxArchiveSettingsUpdate,
): Promise<SandboxArchiveSettings> {
  const response = await fetchWithAuth(config.apiBase, SANDBOX_ARCHIVE_SETTINGS, {
    method: 'PUT',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(settings),
  });
  return jsonOrThrow<SandboxArchiveSettings>(response);
}
