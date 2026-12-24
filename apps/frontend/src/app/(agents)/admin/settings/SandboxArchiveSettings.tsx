'use client';

import { useEffect, useRef, useState, type ReactNode } from 'react';

import type { AgentRunnerHost } from '@/lib/api/admin';
import type {
  ArchiveBucketRefusal,
  SandboxArchiveSettings,
  SandboxArchiveSettingsUpdate,
} from '@/lib/api/adminArchiveSettings';
import { SANDBOX_ARCHIVE_PREFIX } from '@/lib/api/adminArchiveSettings';
import { ErrorText } from '@/components/ui/ErrorText';
import { Callout } from '@/components/ui/Callout';
import { SECTION_HEADING, Section } from '@/components/ui/Section';

import { CheckRow, FINE_PRINT, HeadingAbout } from '../console';
import { AdvancedSettings } from '../AdvancedSettings';
import { Time, countOf } from '../shared';
import type { ReviewOutcome } from './ReviewChangesDialog';
import { CardHeading, OpenReview, ReviewFooter, useReview } from './ReviewedEditing';
import { archiveReviewRows, exactBytes } from './sandboxArchiveReview';
import { LearnMore } from './SettingHelp';
import { ChangedMark, FieldRow, SETTING_GROUP } from './settingRows';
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
    // Enabling archives also enables checkpoints unless an administrator saved an opt-out.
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

/** Another administrator saved after this review opened. */
const STALE_REVIEW =
  'These settings changed after this review. Go back to editing, load the latest settings, then review your changes again.';

const INPUT =
  'ui-input w-full disabled:opacity-50 read-only:border-transparent read-only:bg-transparent read-only:px-0 read-only:shadow-none';

function secretState(configured: boolean): string {
  return configured ? 'Configured · value hidden' : 'Not configured';
}

function ArchiveField({
  id,
  label,
  was,
  type,
  inputMode,
  step,
  value,
  disabled,
  readOnly,
  autoComplete,
  spellCheck,
  placeholder,
  empty = 'Not set',
  onChange,
  about,
  hint,
  error,
}: {
  id: string;
  label: string;
  was?: ReactNode;
  type: 'text' | 'password' | 'number';
  inputMode?: 'numeric';
  step?: string;
  value: string;
  disabled: boolean;
  readOnly: boolean;
  autoComplete?: string;
  spellCheck?: boolean;
  placeholder?: string;
  empty?: string;
  onChange: (value: string) => void;
  about?: ReactNode;
  hint?: string;
  error: string | undefined;
}) {
  return (
    <FieldRow label={label} was={was} about={about} hint={hint} error={error} announceError>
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
        onChange={(event) => onChange(event.target.value)}
        // An example is for typing over. Until Edit, an empty field says it is empty.
        placeholder={readOnly ? empty : placeholder}
        className={INPUT}
      />
    </FieldRow>
  );
}

/**
 * The control plane's refusal of a bucket change, while the draft still names the bucket it
 * refused.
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

function rolloutStatus(hosts: AgentRunnerHost[], revision: number): string {
  if (hosts.length === 0) return 'No active server is available to apply this revision.';
  const pending = hosts.filter(
    (host) => host.sandbox_archive_settings_applied_revision !== revision,
  );
  const applied = `Applied on ${hosts.length - pending.length} of ${countOf(hosts.length, 'server', 'servers')}.`;
  return pending.length > 0
    ? `${applied} Waiting for ${pending.map((host) => host.host).join(', ')}.`
    : applied;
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
   * The page remounts the card after each save; the new card takes focus back to its Edit button.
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
      about: 'The compressed size of one archive, at most 4 GiB.',
    },
    {
      key: 'multipartThresholdBytes' as const,
      targetId: 'archive-setting-multipart_threshold_bytes',
      label: 'Multipart threshold bytes',
      about: 'Archives of this size or more are uploaded in parts. At most 64 MiB.',
    },
    {
      key: 'multipartPartBytes' as const,
      targetId: 'archive-setting-multipart_part_bytes',
      label: 'Multipart part bytes',
      about: 'The size of each uploaded part, from 5 MiB to 64 MiB.',
    },
  ];
  // The collapsed limits stay in view while one of them holds an unsaved change or an error.
  const limitsPending =
    numericFields.some(({ key }) => draft[key] !== editor.saved[key] || errors[key]) ||
    errors.form !== undefined;
  const was = (label: string) => changes.find((row) => row.label === label)?.current;
  const field = (key: Exclude<keyof Draft, 'enabled' | 'checkpointsEnabled'>, label: string) => ({
    label,
    was: was(label),
    value: draft[key],
    disabled: busy,
    readOnly: !editing,
    onChange: (value: string) => set(key, value),
    error: errors[key],
  });

  return (
    <section aria-labelledby="sandbox-archive-settings-title" className={SETTING_GROUP}>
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
        <HeadingAbout
          name="Sandbox archives"
          about={
            <>
              Archive to S3 and delete uses these settings too. Servers hold no S3 credential: the
              control plane signs each of their requests.{' '}
              <LearnMore guide="operations.md#sandbox-archives" about="sandbox archives" />
            </>
          }
        >
          <h2 id="sandbox-archive-settings-title" className={SECTION_HEADING}>
            Sandbox archives
          </h2>
        </HeadingAbout>
      </CardHeading>
      <p className={`pt-2 ${FINE_PRINT}`}>{rolloutStatus(hosts, settings.revision)}</p>
      <form
        noValidate
        className="mt-5"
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
          <Callout role="alert" className="mb-4 text-sm leading-6">
            These settings changed while you were editing. Your draft is preserved, but it cannot be
            saved over the newer revision.{' '}
            <button type="button" onClick={loadLatest} className="font-medium underline">
              Discard the draft and load the latest settings
            </button>
            .
          </Callout>
        )}

        <Section level={3} ruled={false} className="mt-4" title="Archive storage">
          <div>
            <CheckRow
              id="archive-setting-enabled"
              label="Enable sandbox archives"
              mark={<ChangedMark changed={!!was('Enable sandbox archives')} />}
              about="Keeps an initial and a final copy of each sandbox in S3. While off, a deleted chat’s sandbox is removed without a copy."
              checked={draft.enabled}
              disabled={busy || !editing}
              onChange={(event) => set('enabled', event.target.checked)}
            />
            <CheckRow
              id="archive-setting-checkpoints"
              label="Save restorable checkpoints"
              mark={<ChangedMark changed={!!was('Save restorable checkpoints')} />}
              about="Also stores the container’s changes over its image at each clean stop, so that another server can restore the chat once this one is removed. Each stop takes longer. On by default with archives."
              checked={draft.enabled && draft.checkpointsEnabled}
              disabled={busy || !editing || !draft.enabled}
              onChange={(event) => set('checkpointsEnabled', event.target.checked)}
            />

            <div>
              <ArchiveField
                id="archive-setting-s3_uri"
                {...field('bucket', 'S3 bucket')}
                type="text"
                placeholder="my-archive-bucket"
                about={
                  <>
                    Archives go to s3://{draft.bucket || '<bucket>'}/{SANDBOX_ARCHIVE_PREFIX}.
                  </>
                }
                hint="Cannot be changed once a checkpoint or an environment snapshot is stored there."
                error={bucketError}
              />

              <ArchiveField
                id="archive-setting-region"
                {...field('region', 'AWS region')}
                type="text"
                placeholder="us-east-1"
              />

              <ArchiveField
                id="archive-setting-aws_access_key_id"
                {...field('awsAccessKeyId', 'AWS access key ID')}
                type="text"
                autoComplete="off"
                spellCheck={false}
                placeholder="AKIAIOSFODNN7EXAMPLE"
                about="Optional. Without one, the control plane uses its own workload identity, which needs the bucket owner and the KMS key."
              />

              <ArchiveField
                id="archive-setting-aws_secret_access_key"
                {...field('awsSecretAccessKey', 'AWS secret access key')}
                empty={secretState(settings.aws_secret_access_key_configured)}
                type="password"
                autoComplete="new-password"
                spellCheck={false}
                placeholder={
                  settings.aws_secret_access_key_configured
                    ? 'Leave blank to keep the saved secret'
                    : 'wJalrXUtnFEMI/K7MDENG/bPxRfiCYEXAMPLEKEY'
                }
              />

              <ArchiveField
                id="archive-setting-expected_bucket_owner"
                {...field('expectedBucketOwner', 'Expected bucket owner')}
                type="text"
                inputMode="numeric"
                placeholder="123456789012"
              />

              <ArchiveField
                id="archive-setting-kms_key_arn"
                {...field('kmsKeyArn', 'Customer-managed KMS key ARN')}
                type="text"
                placeholder="arn:aws:kms:us-east-1:123456789012:key/00000000-0000-0000-0000-000000000000"
              />
            </div>
          </div>
        </Section>

        <AdvancedSettings count={numericFields.length} pending={limitsPending} className="mt-4">
          <div>
            <h3 className={SECTION_HEADING}>Upload limits</h3>
            <div>
              {numericFields.map(({ key, targetId, label, about }) => (
                <ArchiveField
                  key={key}
                  id={targetId}
                  {...field(key, label)}
                  type="number"
                  inputMode="numeric"
                  step="1"
                  about={about}
                  hint={exactBytes(draft[key]) || undefined}
                />
              ))}
            </div>

            {errors.form && (
              <ErrorText role="alert" className="text-sm">
                {errors.form}
              </ErrorText>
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
          />
        )}
        {settings.updated_at && (
          <p className={`mt-4 ${FINE_PRINT}`}>
            Last saved <Time value={settings.updated_at} />
          </p>
        )}
      </form>
      <OpenReview review={review} busy={busy} stale={stale && STALE_REVIEW} save={onSave} />
    </section>
  );
}
