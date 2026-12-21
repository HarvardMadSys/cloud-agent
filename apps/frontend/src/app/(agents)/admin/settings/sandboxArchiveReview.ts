import type { ReviewRow } from './ReviewChangesDialog';
import { GIB, MIB, type Draft } from './sandboxArchiveValidation';

/** A byte count in the largest unit it is a whole number of, or `''` when it is not a count. */
export function formatBytes(value: string): string {
  const amount = Number(value);
  if (!Number.isSafeInteger(amount) || amount < 1) return '';
  if (amount % GIB === 0) return `${amount / GIB} GiB`;
  if (amount % MIB === 0) return `${amount / MIB} MiB`;
  return `${amount.toLocaleString('en-US')} bytes`;
}

const onOff = (on: boolean) => (on ? 'On' : 'Off');
const text = (value: string) => value.trim() || '(empty)';
const bytes = (value: string) => formatBytes(value) || text(value);

/** Each field of the archive card as the review names and shows it, in the card's order. */
const FIELDS: { key: keyof Draft; label: string; show: (draft: Draft) => string }[] = [
  { key: 'enabled', label: 'Enable sandbox archives', show: (draft) => onOff(draft.enabled) },
  {
    key: 'checkpointsEnabled',
    label: 'Save restorable checkpoints',
    // Checkpoints ride on archives: off whenever archives are.
    show: (draft) => onOff(draft.enabled && draft.checkpointsEnabled),
  },
  { key: 'bucket', label: 'S3 bucket', show: (draft) => text(draft.bucket) },
  { key: 'region', label: 'AWS region', show: (draft) => text(draft.region) },
  {
    key: 'awsAccessKeyId',
    label: 'AWS access key ID',
    show: (draft) => text(draft.awsAccessKeyId),
  },
  {
    key: 'expectedBucketOwner',
    label: 'Expected bucket owner',
    show: (draft) => text(draft.expectedBucketOwner),
  },
  {
    key: 'kmsKeyArn',
    label: 'Customer-managed KMS key ARN',
    show: (draft) => text(draft.kmsKeyArn),
  },
  {
    key: 'maxArchiveBytes',
    label: 'Maximum archive bytes',
    show: (draft) => bytes(draft.maxArchiveBytes),
  },
  {
    key: 'multipartThresholdBytes',
    label: 'Multipart threshold bytes',
    show: (draft) => bytes(draft.multipartThresholdBytes),
  },
  {
    key: 'multipartPartBytes',
    label: 'Multipart part bytes',
    show: (draft) => bytes(draft.multipartPartBytes),
  },
];

const BUCKET_NOTE =
  'The bucket cannot be changed after the first checkpoint or environment snapshot is stored there.';

/**
 * What saving `draft` over `saved` changes, field by field. A new secret
 * access key is shown as set, never as typed.
 */
export function archiveReviewRows(
  saved: Draft,
  draft: Draft,
  secretConfigured: boolean,
): ReviewRow[] {
  const rows: ReviewRow[] = [];
  for (const { key, label, show } of FIELDS) {
    const current = show(saved);
    const next = show(draft);
    if (current !== next) {
      rows.push({ key, label, current, next, note: key === 'bucket' ? BUCKET_NOTE : null });
    }
    if (key === 'awsAccessKeyId' && draft.awsSecretAccessKey) {
      rows.push({
        key: 'awsSecretAccessKey',
        label: 'AWS secret access key',
        current: secretConfigured ? 'Configured · hidden' : 'Not configured',
        next: 'New secret · hidden',
      });
    }
  }
  return rows;
}
