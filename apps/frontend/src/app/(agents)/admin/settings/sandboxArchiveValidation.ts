import type { SandboxArchiveSettingsUpdate } from '@/lib/api/adminArchiveSettings';
import { SANDBOX_ARCHIVE_PREFIX } from '@/lib/api/adminArchiveSettings';

import { isS3BucketName } from './settingValues';

export const MIB = 1024 * 1024;
export const GIB = 1024 * MIB;
const MAX_ARCHIVE_BYTES = 4 * GIB;
const MAX_SINGLE_UPLOAD_BYTES = 64 * MIB;
const MIN_MULTIPART_PART_BYTES = 5 * MIB;
const MAX_MULTIPART_PART_BYTES = 64 * MIB;
const MAX_MULTIPART_PARTS = 10_000;

const KMS_KEY_ARN = /^arn:([^:]+):kms:([a-z0-9-]+):([0-9]{12}):key\/([A-Za-z0-9-]+)$/;
const ACCESS_KEY_ID = /^[A-Z0-9]{20}$/;
const SECRET_ACCESS_KEY = /^[A-Za-z0-9/+=]{40}$/;

export interface Draft {
  enabled: boolean;
  checkpointsEnabled: boolean;
  bucket: string;
  region: string;
  kmsKeyArn: string;
  expectedBucketOwner: string;
  awsAccessKeyId: string;
  awsSecretAccessKey: string;
  maxArchiveBytes: string;
  multipartThresholdBytes: string;
  multipartPartBytes: string;
}

export type DraftErrors = Partial<Record<keyof Draft | 'form', string>>;

export type ByteCount = { ok: true; value: number } | { ok: false; error: string };

interface SavedAccessKey {
  accessKeyId: string;
  secretConfigured: boolean;
}

interface UploadLimits {
  maxArchiveBytes: number;
  multipartThresholdBytes: number;
  multipartPartBytes: number;
}

export function parseByteCount(raw: string, minimum: number, maximum: number): ByteCount {
  const value = Number(raw);
  return raw.trim() !== '' && Number.isSafeInteger(value) && value >= minimum && value <= maximum
    ? { ok: true, value }
    : { ok: false, error: `Enter a whole number from ${minimum} to ${maximum}.` };
}

function bucketErrors(bucket: string): DraftErrors {
  return isS3BucketName(bucket)
    ? {}
    : { bucket: 'Enter an S3 bucket name: 3 to 63 lowercase letters, digits, dots or hyphens.' };
}

/**
 * `keepingSecret`: the draft names the saved key ID and leaves the secret blank. A draft that signs
 * with an access key needs no bucket owner or KMS key.
 */
function accessKeyUse(
  draft: Draft,
  saved: SavedAccessKey,
): { keepingSecret: boolean; usingAccessKey: boolean } {
  const { awsAccessKeyId, awsSecretAccessKey } = draft;
  const keepingSecret =
    saved.secretConfigured &&
    awsAccessKeyId !== '' &&
    awsAccessKeyId === saved.accessKeyId &&
    awsSecretAccessKey === '';
  const usingAccessKey =
    ACCESS_KEY_ID.test(awsAccessKeyId) &&
    (keepingSecret || SECRET_ACCESS_KEY.test(awsSecretAccessKey));
  return { keepingSecret, usingAccessKey };
}

function regionErrors(draft: Draft): DraftErrors {
  const errors: DraftErrors = {};
  const { region } = draft;
  if (draft.enabled && region === '') errors.region = 'Enter the AWS region.';
  else if (region !== '' && region.trim() !== region)
    errors.region = 'Remove leading or trailing spaces.';
  else if (region.length > 128) errors.region = 'Enter a region of at most 128 characters.';
  return errors;
}

function accessKeyErrors(draft: Draft, keepingSecret: boolean): DraftErrors {
  const errors: DraftErrors = {};
  const { awsAccessKeyId, awsSecretAccessKey } = draft;
  if (awsAccessKeyId !== '' && !ACCESS_KEY_ID.test(awsAccessKeyId)) {
    errors.awsAccessKeyId = 'Enter a 20-character AWS access key ID.';
  }
  if (
    (awsAccessKeyId !== '' || awsSecretAccessKey !== '') &&
    !keepingSecret &&
    !SECRET_ACCESS_KEY.test(awsSecretAccessKey)
  ) {
    errors.awsSecretAccessKey = 'Enter the AWS secret access key.';
  }
  if (awsSecretAccessKey !== '' && awsAccessKeyId === '') {
    errors.awsAccessKeyId = 'Enter the AWS access key ID.';
  }
  return errors;
}

function bucketOwnerErrors(draft: Draft, usingAccessKey: boolean): DraftErrors {
  const errors: DraftErrors = {};
  const { expectedBucketOwner } = draft;
  if (draft.enabled && !usingAccessKey && expectedBucketOwner === '') {
    errors.expectedBucketOwner = 'Enter the expected bucket owner.';
  } else if (expectedBucketOwner !== '' && !/^[0-9]{12}$/.test(expectedBucketOwner)) {
    errors.expectedBucketOwner = 'Enter a 12-digit AWS account ID.';
  }
  return errors;
}

function kmsKeyErrors(draft: Draft, usingAccessKey: boolean): DraftErrors {
  const errors: DraftErrors = {};
  const { region, kmsKeyArn, expectedBucketOwner } = draft;
  const kmsMatch = KMS_KEY_ARN.exec(kmsKeyArn);
  if (draft.enabled && !usingAccessKey && kmsKeyArn === '') {
    errors.kmsKeyArn = 'Enter the customer-managed KMS key ARN.';
  } else if (kmsKeyArn.length > 2048) {
    errors.kmsKeyArn = 'Enter a KMS key ARN of at most 2048 characters.';
  } else if (kmsKeyArn !== '' && kmsMatch === null) {
    errors.kmsKeyArn = 'Enter a KMS key ARN ending in key/<key-id>; aliases are not accepted.';
  } else if (kmsMatch !== null) {
    if (region !== '' && kmsMatch[2] !== region) {
      errors.kmsKeyArn = 'The KMS key region must match the archive region.';
    } else if (expectedBucketOwner !== '' && kmsMatch[3] !== expectedBucketOwner) {
      errors.kmsKeyArn = 'The KMS key account must match the expected bucket owner.';
    }
  }
  return errors;
}

/**
 * The threshold may not pass the archive size, and an archive may not take more than
 * `MAX_MULTIPART_PARTS` parts.
 */
function uploadLimits(
  draft: Draft,
): { ok: true; value: UploadLimits } | { ok: false; errors: DraftErrors } {
  const errors: DraftErrors = {};
  const maxArchive = parseByteCount(draft.maxArchiveBytes, 1, MAX_ARCHIVE_BYTES);
  if (!maxArchive.ok) errors.maxArchiveBytes = maxArchive.error;

  const thresholdMaximum = maxArchive.ok
    ? Math.min(maxArchive.value, MAX_SINGLE_UPLOAD_BYTES)
    : MAX_SINGLE_UPLOAD_BYTES;
  const threshold = parseByteCount(draft.multipartThresholdBytes, 1, thresholdMaximum);
  if (!threshold.ok) errors.multipartThresholdBytes = threshold.error;

  const part = parseByteCount(
    draft.multipartPartBytes,
    MIN_MULTIPART_PART_BYTES,
    MAX_MULTIPART_PART_BYTES,
  );
  if (!part.ok) errors.multipartPartBytes = part.error;

  if (maxArchive.ok && part.ok && Math.ceil(maxArchive.value / part.value) > MAX_MULTIPART_PARTS) {
    errors.form = `Choose a larger multipart part size so an archive uses at most ${MAX_MULTIPART_PARTS} parts.`;
  }

  if (!maxArchive.ok || !threshold.ok || !part.ok || errors.form !== undefined) {
    return { ok: false, errors };
  }
  return {
    ok: true,
    value: {
      maxArchiveBytes: maxArchive.value,
      multipartThresholdBytes: threshold.value,
      multipartPartBytes: part.value,
    },
  };
}

export function validateSandboxArchiveSettings(
  draft: Draft,
  revision: number,
  saved: SavedAccessKey = {
    accessKeyId: '',
    secretConfigured: false,
  },
): { update: SandboxArchiveSettingsUpdate } | { errors: DraftErrors } {
  const { keepingSecret, usingAccessKey } = accessKeyUse(draft, saved);
  const errors: DraftErrors = {
    ...bucketErrors(draft.bucket),
    ...regionErrors(draft),
    ...accessKeyErrors(draft, keepingSecret),
    ...bucketOwnerErrors(draft, usingAccessKey),
    ...kmsKeyErrors(draft, usingAccessKey),
  };
  const limits = uploadLimits(draft);
  if (!limits.ok) return { errors: { ...errors, ...limits.errors } };
  if (Object.keys(errors).length > 0) return { errors };
  return {
    update: {
      enabled: draft.enabled,
      s3_uri: `s3://${draft.bucket}/${SANDBOX_ARCHIVE_PREFIX}`,
      // The server refuses checkpoints without archives.
      checkpoints_enabled: draft.enabled && draft.checkpointsEnabled,
      region: draft.region,
      kms_key_arn: draft.kmsKeyArn,
      expected_bucket_owner: draft.expectedBucketOwner,
      aws_access_key_id: draft.awsAccessKeyId,
      aws_secret_access_key: draft.awsSecretAccessKey,
      max_archive_bytes: limits.value.maxArchiveBytes,
      multipart_threshold_bytes: limits.value.multipartThresholdBytes,
      multipart_part_bytes: limits.value.multipartPartBytes,
      revision,
    },
  };
}
