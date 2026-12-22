import { APIError } from '@/lib/utils/errors';

import { getJson, jsonRequest, requestJson } from './request';

const SANDBOX_ARCHIVE_SETTINGS = '/admin/agent/sandbox-archive-settings';

export const SANDBOX_ARCHIVE_PREFIX = 'cloud-agent/sandbox';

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
  checkpoints_enabled: boolean;
}

/** Leaving `s3_uri` out keeps the stored destination. */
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
