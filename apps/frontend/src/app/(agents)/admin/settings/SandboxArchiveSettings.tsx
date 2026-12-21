'use client';

import { useEffect, useRef, useState, type ReactNode } from 'react';

import type { AgentRunnerHost } from '@/lib/api/admin';
import type {
  ArchiveBucketRefusal,
  SandboxArchiveSettings,
  SandboxArchiveSettingsUpdate,
} from '@/lib/api/adminArchiveSettings';
import { SANDBOX_ARCHIVE_PREFIX } from '@/lib/api/adminArchiveSettings';

import { AdvancedSettings, SettingsSection } from '../SettingsSection';
import { Time } from '../shared';
import type { ReviewOutcome } from './ReviewChangesDialog';
import { CardHeading, OpenReview, ReviewFooter, useReview } from './ReviewedEditing';
import { archiveReviewRows, formatBytes } from './sandboxArchiveReview';
import { LearnMore } from './SettingHelp';
import {
  validateSandboxArchiveSettings,
  type Draft,
  type DraftErrors,
} from './sandboxArchiveValidation';

interface EditorState {
  draft: Draft;
  saved: Draft;
  revision: number;
}

/** The bucket of `s3://<bucket>/cloud-agent/sandbox`, the only part that is a setting. */
function bucketOf(s3Uri: string): string {
  const prefix = 's3://';
  const suffix = `/${SANDBOX_ARCHIVE_PREFIX}`;
  return s3Uri.startsWith(prefix) && s3Uri.endsWith(suffix)
    ? s3Uri.slice(prefix.length, -suffix.length)
    : s3Uri;
}

function initialDraft(settings: SandboxArchiveSettings): Draft {
  return {
    enabled: settings.enabled,
    bucket: bucketOf(settings.s3_uri),
    // On by default: enabling archives also enables checkpoints unless an
    // administrator saved an opt-out.
    checkpointsEnabled: settings.enabled ? settings.checkpoints_enabled : true,
    region: settings.region,
    kmsKeyArn: settings.kms_key_arn,
    expectedBucketOwner: settings.expected_bucket_owner,
    awsAccessKeyId: settings.aws_access_key_id,
    awsSecretAccessKey: '',
    maxArchiveBytes: String(settings.max_archive_bytes),
    multipartThresholdBytes: String(settings.multipart_threshold_bytes),
    multipartPartBytes: String(settings.multipart_part_bytes),
  };
}

function draftsMatch(left: Draft, right: Draft): boolean {
  return (Object.keys(left) as (keyof Draft)[]).every((key) => left[key] === right[key]);
}

/** Why a review opened before another administrator saved can no longer be applied. */
const STALE_REVIEW =
  'These settings changed after this review. Go back to editing, load the latest settings, then review your changes again.';

const INPUT =
  'mt-1 w-full rounded-md border border-gray-200 bg-white px-3 py-2 text-sm text-gray-800 shadow-sm disabled:opacity-50 read-only:bg-gray-50 aria-[invalid=true]:border-red-400 dark:border-white/10 dark:bg-gray-950 dark:text-gray-100 dark:read-only:bg-gray-950/50';

function ErrorText({ id, error }: { id: string; error: string | undefined }) {
  return error ? (
    <p id={id} role="alert" className="mt-1 text-xs text-red-600 dark:text-red-400">
      {error}
    </p>
  ) : null;
}

/**
 * One labelled input of the card, with a note under it and its error. The
 * input's accessible description names the note; an error is named beside the
 * note when `keptBesideError` is set, and in its place otherwise.
 */
function ArchiveField({
  id,
  label,
  wide = false,
  type,
  inputMode,
  step,
  value,
  disabled,
  readOnly,
  autoComplete,
  spellCheck,
  placeholder,
  onChange,
  note,
  errorId,
  error,
}: {
  id: string;
  label: string;
  /** Spans both columns of the grid. */
  wide?: boolean;
  type: 'text' | 'password' | 'number';
  inputMode?: 'numeric';
  step?: string;
  value: string;
  disabled: boolean;
  /** Shown, not edited: the card is not being edited. */
  readOnly: boolean;
  autoComplete?: string;
  spellCheck?: boolean;
  placeholder?: string;
  onChange: (value: string) => void;
  note?: { id: string; text: ReactNode; keptBesideError: boolean };
  errorId: string;
  error: string | undefined;
}) {
  let describedBy = note?.id;
  if (error) describedBy = note?.keptBesideError ? `${note.id} ${errorId}` : errorId;
  return (
    <label
      className={`${wide ? 'sm:col-span-2 ' : ''}text-sm font-medium text-gray-800 dark:text-gray-200`}
    >
      {label}
      <input
        id={id}
        type={type}
        inputMode={inputMode}
        step={step}
        value={value}
        disabled={disabled}
        readOnly={readOnly}
        autoComplete={autoComplete}
        spellCheck={spellCheck}
        aria-label={label}
        aria-invalid={error !== undefined}
        aria-describedby={describedBy}
        onChange={(event) => onChange(event.target.value)}
        placeholder={placeholder}
        className={INPUT}
      />
      {note && (
        <span
          id={note.id}
          className="mt-1 block text-xs font-normal text-gray-500 dark:text-gray-400"
        >
          {note.text}
        </span>
      )}
      <ErrorText id={errorId} error={error} />
    </label>
  );
}

/**
 * The control plane's refusal of a bucket change while it still answers the
 * draft: the draft names the bucket it refused, which is not the saved one.
 * Whether archives are enabled does not matter, since the bucket stays either
 * way.
 */
function refusedBucket(
  refusal: ArchiveBucketRefusal | null,
  bucket: string,
  savedBucket: string,
): string | undefined {
  return refusal && refusal.bucket === bucket && bucket !== savedBucket
    ? refusal.message
    : undefined;
}

/**
 * How far the saved revision has reached: how many servers applied it, then
 * the names of those still waiting, if any.
 */
function rolloutStatus(
  hosts: AgentRunnerHost[],
  revision: number,
): { rolloutText: string; pendingText: string } {
  const appliedHosts = hosts.filter(
    (host) => host.sandbox_archive_settings_applied_revision === revision,
  );
  const pendingHosts = hosts.filter(
    (host) => host.sandbox_archive_settings_applied_revision !== revision,
  );
  const rolloutText =
    hosts.length === 0
      ? 'No active server is available to apply this revision.'
      : `Applied on ${appliedHosts.length} of ${hosts.length} ${hosts.length === 1 ? 'server' : 'servers'}.`;
  const pendingText =
    pendingHosts.length > 0
      ? ` Waiting for ${pendingHosts.map((host) => host.host).join(', ')}.`
      : '';
  return { rolloutText, pendingText };
}

export default function SandboxArchiveSettingsCard({
  settings,
  hosts = [],
  busy,
  refusal = null,
  focusEditOnMount = false,
  onSave,
  onDiscard,
}: {
  settings: SandboxArchiveSettings;
  hosts?: AgentRunnerHost[];
  busy: boolean;
  /** A bucket change the control plane refused; said beside the bucket while it applies. */
  refusal?: ArchiveBucketRefusal | null;
  /**
   * The page remounts the card after each save, to drop the saved draft; the
   * new card takes focus back to its Edit button, where the save started.
   */
  focusEditOnMount?: boolean;
  onSave: (update: SandboxArchiveSettingsUpdate) => Promise<ReviewOutcome>;
  /** Told when the draft is discarded, which a refusal of its save no longer answers. */
  onDiscard?: () => void;
}) {
  const [editor, setEditor] = useState<EditorState>(() => {
    const saved = initialDraft(settings);
    return { draft: saved, saved, revision: settings.revision };
  });
  const [errors, setErrors] = useState<DraftErrors>({});
  const [editing, setEditing] = useState(false);
  const editButton = useRef<HTMLButtonElement>(null);
  const review = useReview<SandboxArchiveSettingsUpdate>();
  const { draft } = editor;
  const dirty = !draftsMatch(draft, editor.saved);
  const bucketError =
    errors.bucket ?? refusedBucket(refusal, draft.bucket, bucketOf(settings.s3_uri));
  const stale = dirty && editor.revision !== settings.revision;
  const changes = archiveReviewRows(editor.saved, draft, settings.aws_secret_access_key_configured);

  const focusOnMount = useRef(focusEditOnMount);
  useEffect(() => {
    if (focusOnMount.current) editButton.current?.focus();
  }, []);

  useEffect(() => {
    setEditor((current) => {
      if (current.revision === settings.revision || !draftsMatch(current.draft, current.saved)) {
        return current;
      }
      const saved = initialDraft(settings);
      return { draft: saved, saved, revision: settings.revision };
    });
  }, [settings]);

  const set = <Key extends keyof Draft>(key: Key, value: Draft[Key]) => {
    setEditor((current) => ({
      ...current,
      draft: { ...current.draft, [key]: value },
    }));
    setErrors((current) => ({ ...current, [key]: undefined, form: undefined }));
  };
  const loadLatest = () => {
    const saved = initialDraft(settings);
    setEditor({ draft: saved, saved, revision: settings.revision });
    setErrors({});
    onDiscard?.();
  };
  const cancel = () => {
    loadLatest();
    setEditing(false);
    requestAnimationFrame(() => editButton.current?.focus());
  };

  const numericFields = [
    {
      key: 'maxArchiveBytes' as const,
      targetId: 'archive-setting-max_archive_bytes',
      label: 'Maximum archive bytes',
      description: 'Maximum compressed size of one archive. Hard limit: 4 GiB.',
    },
    {
      key: 'multipartThresholdBytes' as const,
      targetId: 'archive-setting-multipart_threshold_bytes',
      label: 'Multipart threshold bytes',
      description: 'Archives at or above this size use multipart upload. Maximum: 64 MiB.',
    },
    {
      key: 'multipartPartBytes' as const,
      targetId: 'archive-setting-multipart_part_bytes',
      label: 'Multipart part bytes',
      description: 'Size of each uploaded part, from 5 MiB through 64 MiB.',
    },
  ];
  // The upload limits are collapsed under Advanced, except while one of them
  // holds an unsaved change or an error, which must stay in view.
  const limitsPending =
    numericFields.some(({ key }) => draft[key] !== editor.saved[key] || errors[key]) ||
    errors.form !== undefined;
  const { rolloutText, pendingText } = rolloutStatus(hosts, settings.revision);

  return (
    <section
      aria-labelledby="sandbox-archive-settings-title"
      className="mt-8 rounded-2xl border border-gray-200 bg-white p-5 dark:border-white/10 dark:bg-gray-900"
    >
      <CardHeading
        editing={editing}
        canEdit
        busy={busy}
        editLabel="Edit Sandbox archives"
        editButton={editButton}
        onEdit={() => {
          setEditing(true);
          requestAnimationFrame(() => document.getElementById('archive-setting-enabled')?.focus());
        }}
      >
        <h2
          id="sandbox-archive-settings-title"
          className="text-base font-semibold text-gray-900 dark:text-gray-50"
        >
          Sandbox archives
        </h2>
      </CardHeading>
      <p className="mt-1 text-xs text-gray-500 dark:text-gray-400">
        Archive to S3 and delete uses these settings too. The control plane signs every archive
        request, so hosts hold no S3 credential.{' '}
        <LearnMore guide="operations.md#sandbox-archives" about="sandbox archives" />
      </p>
      <p className="mt-1 text-[12px] text-gray-500 dark:text-gray-400">
        {rolloutText}
        {pendingText}
      </p>
      <form
        noValidate
        className="mt-5 space-y-5"
        onSubmit={(event) => {
          event.preventDefault();
          const result = validateSandboxArchiveSettings(draft, editor.revision, {
            accessKeyId: editor.saved.awsAccessKeyId,
            secretConfigured: settings.aws_secret_access_key_configured,
          });
          if ('errors' in result) {
            setErrors(result.errors);
            return;
          }
          setErrors({});
          review.open(changes, result.update);
        }}
      >
        {stale && (
          <div
            role="alert"
            className="rounded-lg border border-amber-200 bg-amber-50 px-3 py-2 text-sm text-amber-800 dark:border-amber-500/25 dark:bg-amber-500/10 dark:text-amber-300"
          >
            These settings changed while you were editing. Your draft is preserved, but it cannot be
            saved over the newer revision.{' '}
            <button type="button" onClick={loadLatest} className="font-medium underline">
              Discard the draft and load the latest settings
            </button>
            .
          </div>
        )}

        <SettingsSection
          title="Archive storage"
          description="Enable archives and configure their destination, ownership, and encryption."
        >
          <div className="space-y-4">
            <label className="flex items-start gap-3 text-sm text-gray-800 dark:text-gray-200">
              <input
                id="archive-setting-enabled"
                type="checkbox"
                aria-label="Enable sandbox archives"
                aria-describedby="archive-enabled-description"
                checked={draft.enabled}
                disabled={busy || !editing}
                onChange={(event) => set('enabled', event.target.checked)}
                className="mt-0.5 h-4 w-4 rounded border-gray-300 text-crimson focus:ring-crimson dark:border-white/20 dark:bg-gray-950"
              />
              <span>
                <span className="block font-medium">Enable sandbox archives</span>
                <span
                  id="archive-enabled-description"
                  className="mt-0.5 block text-xs text-gray-500 dark:text-gray-400"
                >
                  Keeps an initial and a final copy of each sandbox in S3. While off, a deleted
                  chat&apos;s sandbox is removed without one.
                </span>
              </span>
            </label>
            <label className="flex items-start gap-3 text-sm text-gray-800 dark:text-gray-200">
              <input
                id="archive-setting-checkpoints"
                type="checkbox"
                aria-label="Save restorable checkpoints"
                aria-describedby="archive-checkpoints-description"
                checked={draft.enabled && draft.checkpointsEnabled}
                disabled={busy || !editing || !draft.enabled}
                onChange={(event) => set('checkpointsEnabled', event.target.checked)}
                className="mt-0.5 h-4 w-4 rounded border-gray-300 text-crimson focus:ring-crimson dark:border-white/20 dark:bg-gray-950"
              />
              <span>
                <span className="block font-medium">Save restorable checkpoints</span>
                <span
                  id="archive-checkpoints-description"
                  className="mt-0.5 block text-xs text-gray-500 dark:text-gray-400"
                >
                  On by default with archives. At each clean stop, also store the container&apos;s
                  changes over its image, so another server can restore the chat once this one is
                  removed. Adds a commit and export to each stop.
                </span>
              </span>
            </label>

            <div className="grid gap-4 sm:grid-cols-2">
              <ArchiveField
                id="archive-setting-s3_uri"
                label="S3 bucket"
                wide
                type="text"
                value={draft.bucket}
                disabled={busy}
                readOnly={!editing}
                onChange={(value) => set('bucket', value)}
                placeholder="my-archive-bucket"
                note={{
                  id: 'archive-destination-description',
                  keptBesideError: true,
                  text: (
                    <>
                      Archives go to s3://{draft.bucket || '<bucket>'}/{SANDBOX_ARCHIVE_PREFIX}.
                      Choose the bucket once: it cannot be changed after the first checkpoint or
                      environment snapshot is stored there, and moving a deployment to another
                      bucket is not supported.
                    </>
                  ),
                }}
                errorId="archive-bucket-error"
                error={bucketError}
              />

              <ArchiveField
                id="archive-setting-region"
                label="AWS region"
                type="text"
                value={draft.region}
                disabled={busy}
                readOnly={!editing}
                onChange={(value) => set('region', value)}
                placeholder="us-east-1"
                errorId="archive-region-error"
                error={errors.region}
              />

              <ArchiveField
                id="archive-setting-aws_access_key_id"
                label="AWS access key ID"
                type="text"
                value={draft.awsAccessKeyId}
                disabled={busy}
                readOnly={!editing}
                autoComplete="off"
                spellCheck={false}
                onChange={(value) => set('awsAccessKeyId', value)}
                placeholder="AKIAIOSFODNN7EXAMPLE"
                note={{
                  id: 'archive-access-key-hint',
                  keptBesideError: false,
                  text: 'Optional. Without one, the control plane uses its own workload identity, which needs the bucket owner and KMS key.',
                }}
                errorId="archive-access-key-error"
                error={errors.awsAccessKeyId}
              />

              <ArchiveField
                id="archive-setting-aws_secret_access_key"
                label="AWS secret access key"
                type="password"
                value={draft.awsSecretAccessKey}
                disabled={busy}
                readOnly={!editing}
                autoComplete="new-password"
                spellCheck={false}
                onChange={(value) => set('awsSecretAccessKey', value)}
                placeholder={
                  settings.aws_secret_access_key_configured
                    ? 'Leave blank to keep the saved secret'
                    : 'wJalrXUtnFEMI/K7MDENG/bPxRfiCYEXAMPLEKEY'
                }
                note={{
                  id: 'archive-secret-key-hint',
                  keptBesideError: false,
                  text: 'Write-only. It is not shown again after saving.',
                }}
                errorId="archive-secret-key-error"
                error={errors.awsSecretAccessKey}
              />

              <ArchiveField
                id="archive-setting-expected_bucket_owner"
                label="Expected bucket owner"
                type="text"
                inputMode="numeric"
                value={draft.expectedBucketOwner}
                disabled={busy}
                readOnly={!editing}
                onChange={(value) => set('expectedBucketOwner', value)}
                placeholder="123456789012"
                errorId="archive-bucket-owner-error"
                error={errors.expectedBucketOwner}
              />

              <ArchiveField
                id="archive-setting-kms_key_arn"
                label="Customer-managed KMS key ARN"
                wide
                type="text"
                value={draft.kmsKeyArn}
                disabled={busy}
                readOnly={!editing}
                onChange={(value) => set('kmsKeyArn', value)}
                placeholder="arn:aws:kms:us-east-1:123456789012:key/00000000-0000-0000-0000-000000000000"
                errorId="archive-kms-error"
                error={errors.kmsKeyArn}
              />
            </div>
          </div>
        </SettingsSection>

        <AdvancedSettings
          count={numericFields.length}
          description="Archive size limits and multipart uploads, which most deployments keep at their defaults."
          pending={limitsPending}
          className="mt-0"
        >
          <div className="space-y-4">
            <h3 className="text-base font-semibold text-foreground">Upload limits</h3>
            <div className="grid gap-4 sm:grid-cols-2">
              {numericFields.map(({ key, targetId, label, description }) => (
                <ArchiveField
                  key={key}
                  id={targetId}
                  label={label}
                  type="number"
                  inputMode="numeric"
                  step="1"
                  value={draft[key]}
                  disabled={busy}
                  readOnly={!editing}
                  onChange={(value) => set(key, value)}
                  note={{
                    id: `archive-${key}-description`,
                    keptBesideError: true,
                    text: (
                      <>
                        {description}{' '}
                        {formatBytes(draft[key]) && `Current: ${formatBytes(draft[key])}.`}
                      </>
                    ),
                  }}
                  errorId={`archive-${key}-error`}
                  error={errors[key]}
                />
              ))}
            </div>

            {errors.form && (
              <p role="alert" className="text-sm text-red-600 dark:text-red-400">
                {errors.form}
              </p>
            )}
          </div>
        </AdvancedSettings>

        {editing && (
          <ReviewFooter
            subject="Sandbox archives"
            changed={changes.length}
            busy={busy}
            canReview={!stale}
            onCancel={cancel}
            onReview={(button) => {
              review.returnFocus.current = button;
            }}
            className="border-t border-border pt-4"
          />
        )}
        {settings.updated_at && (
          <p className="text-xs text-gray-500 dark:text-gray-400">
            Last saved <Time value={settings.updated_at} />
          </p>
        )}
      </form>
      {/* Once saved, the page replaces this card with one that starts from the saved settings. */}
      <OpenReview
        review={review}
        busy={busy}
        stale={stale && STALE_REVIEW}
        description="Every server applies these settings from its next heartbeat. Check the values before applying."
        save={onSave}
      />
    </section>
  );
}
