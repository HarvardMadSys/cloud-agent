// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';

import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import type { ReactElement } from 'react';
import { afterEach, describe, expect, it, vi } from 'vitest';

import type { AgentRunnerHost } from '@/lib/api/admin';
import type {
  SandboxArchiveSettings,
  SandboxArchiveSettingsUpdate,
} from '@/lib/api/adminArchiveSettings';
import { applyChanges, startEditing } from '@/test/reviewedSettings';

import type { ReviewOutcome } from './ReviewChangesDialog';
import SandboxArchiveSettingsCard from './SandboxArchiveSettings';
import { sandboxArchiveSettings } from './settingsTestFixtures';

const KMS_ARN = 'arn:aws:kms:us-east-1:123456789012:key/00000000-0000-0000-0000-000000000000';

function settings(over: Partial<SandboxArchiveSettings> = {}): SandboxArchiveSettings {
  return sandboxArchiveSettings({ revision: 7, ...over });
}

const CARD = 'Sandbox archives';

/** A save the page accepts. */
function saving() {
  return vi.fn<(update: SandboxArchiveSettingsUpdate) => Promise<ReviewOutcome>>(async () => ({
    saved: true,
  }));
}

/** The card, open for editing: it is read-only until Edit. */
function edit(card: ReactElement) {
  const view = render(card);
  startEditing(CARD);
  return view;
}

/** Review changes, then Apply changes if the drafts pass their checks and the review opens. */
function save() {
  fireEvent.click(screen.getByRole('button', { name: `Review ${CARD} changes` }));
  const review = screen.queryByRole('dialog', { name: 'Review changes' });
  if (review) applyChanges(review);
}

afterEach(cleanup);

describe('sandbox archive settings card', () => {
  it('shows the bucket under its fixed prefix and an access key instead of requiring a KMS key', () => {
    render(<SandboxArchiveSettingsCard settings={settings()} busy={false} onSave={saving()} />);

    expect(screen.getByLabelText('S3 bucket')).toHaveValue('archive-bucket');
    // Read-only until Edit, with nothing to review yet.
    expect(screen.getByLabelText('S3 bucket')).toHaveAttribute('readonly');
    expect(screen.getByLabelText('Enable sandbox archives')).toBeDisabled();
    expect(
      screen.queryByRole('button', { name: `Review ${CARD} changes` }),
    ).not.toBeInTheDocument();
    startEditing(CARD);
    expect(screen.getByLabelText('S3 bucket')).not.toHaveAttribute('readonly');
    expect(screen.getByLabelText('Enable sandbox archives')).toBeEnabled();
    expect(screen.getByLabelText('S3 bucket')).toHaveAttribute('placeholder', 'my-archive-bucket');
    expect(screen.getByLabelText('S3 bucket')).toHaveAccessibleDescription(
      'Archives go to s3://archive-bucket/cloud-agent/sandbox. Choose the bucket once: it ' +
        'cannot be changed after the first checkpoint or environment snapshot is stored ' +
        'there, and moving a deployment to another bucket is not supported.',
    );
    expect(screen.getByLabelText('AWS access key ID')).toBeInTheDocument();
    expect(screen.getByLabelText('AWS secret access key')).toHaveAttribute('type', 'password');
    expect(screen.getByLabelText('AWS access key ID').closest('details')).toBeNull();
    expect(screen.getByRole('button', { name: `Review ${CARD} changes` })).toBeDisabled();
    expect(screen.getByLabelText('Maximum archive bytes')).toHaveAccessibleDescription(
      'Maximum compressed size of one archive. Hard limit: 4 GiB. Current: 2 GiB.',
    );
    expect(screen.getByLabelText('Enable sandbox archives').closest('details')).toBeNull();
    expect(screen.getByLabelText('AWS region').closest('details')).toBeNull();
    expect(screen.getByLabelText('Expected bucket owner').closest('details')).toBeNull();
    expect(screen.getByLabelText('Customer-managed KMS key ARN').closest('details')).toBeNull();
    expect(screen.getByRole('heading', { name: 'Archive storage' })).toBeVisible();
    // Upload size tuning is collapsed under Advanced until opened.
    expect(screen.getByText('Advanced').closest('summary')).toHaveTextContent('Advanced3 settings');
    for (const label of [
      'Maximum archive bytes',
      'Multipart threshold bytes',
      'Multipart part bytes',
    ]) {
      expect(screen.getByLabelText(label)).not.toBeVisible();
    }
    fireEvent.click(screen.getByText('Advanced'));
    expect(screen.getByRole('heading', { name: 'Upload limits' })).toBeVisible();
    expect(screen.getByLabelText('Maximum archive bytes')).toBeVisible();
    expect(screen.getByLabelText('Multipart threshold bytes')).toBeVisible();
    expect(screen.getByLabelText('Multipart part bytes')).toBeVisible();
  });

  it('sums up the switch and the access key, and links the guide that explains the rest', () => {
    render(<SandboxArchiveSettingsCard settings={settings()} busy={false} onSave={vi.fn()} />);

    expect(screen.getByLabelText('Enable sandbox archives')).toHaveAccessibleDescription(
      "Keeps an initial and a final copy of each sandbox in S3. While off, a deleted chat's " +
        'sandbox is removed without one.',
    );
    expect(screen.getByLabelText('AWS access key ID')).toHaveAccessibleDescription(
      'Optional. Without one, the control plane uses its own workload identity, which needs ' +
        'the bucket owner and KMS key.',
    );
    expect(
      screen.getByRole('link', { name: 'Learn more about sandbox archives (opens in a new tab)' }),
    ).toHaveAttribute(
      'href',
      'https://doc.agent.hybridinference.org/operations.html#sandbox-archives',
    );
  });

  it('separates saved policy from sandbox manager rollout by revision, counting every server toward another bucket', () => {
    const hosts = [
      { host: 'runner-a', sandbox_archive_settings_applied_revision: 7 },
      { host: 'runner-b', sandbox_archive_settings_applied_revision: 6 },
      // Never confirmed a revision: it waits like any other.
      { host: 'runner-c', sandbox_archive_settings_applied_revision: null },
    ] as AgentRunnerHost[];
    render(
      <SandboxArchiveSettingsCard
        settings={settings({ enabled: true, s3_uri: 's3://example-archives/cloud-agent/sandbox' })}
        hosts={hosts}
        busy={false}
        onSave={vi.fn()}
      />,
    );

    expect(screen.getByLabelText('S3 bucket')).toHaveValue('example-archives');
    expect(screen.getByText(/^Applied on/)).toHaveTextContent(
      'Applied on 1 of 3 servers. Waiting for runner-b, runner-c.',
    );
  });

  it('says when no server can apply the revision, and counts a single server', () => {
    const view = render(
      <SandboxArchiveSettingsCard settings={settings()} busy={false} onSave={vi.fn()} />,
    );
    expect(
      screen.getByText('No active server is available to apply this revision.'),
    ).toBeInTheDocument();

    const runner = { host: 'runner-a', sandbox_archive_settings_applied_revision: 7 };
    view.rerender(
      <SandboxArchiveSettingsCard
        settings={settings()}
        hosts={[runner] as AgentRunnerHost[]}
        busy={false}
        onSave={vi.fn()}
      />,
    );
    expect(screen.getByText(/^Applied on/)).toHaveTextContent(/^Applied on 1 of 1 server\.$/);

    view.rerender(
      <SandboxArchiveSettingsCard
        settings={settings()}
        hosts={[{ ...runner, sandbox_archive_settings_applied_revision: 6 }] as AgentRunnerHost[]}
        busy={false}
        onSave={vi.fn()}
      />,
    );
    expect(screen.getByText(/^Applied on/)).toHaveTextContent(
      /^Applied on 0 of 1 server\. Waiting for runner-a\.$/,
    );
  });

  it('saves another bucket under the fixed prefix and refuses an invalid name', () => {
    const onSave = saving();
    edit(<SandboxArchiveSettingsCard settings={settings()} busy={false} onSave={onSave} />);

    fireEvent.change(screen.getByLabelText('S3 bucket'), { target: { value: 'Example_Archives' } });
    save();
    expect(
      screen.getByText(
        'Enter an S3 bucket name: 3 to 63 lowercase letters, digits, dots or hyphens.',
      ),
    ).toBeInTheDocument();
    expect(onSave).not.toHaveBeenCalled();

    fireEvent.change(screen.getByLabelText('S3 bucket'), { target: { value: 'example-archives' } });
    fireEvent.click(screen.getByRole('button', { name: `Review ${CARD} changes` }));
    const review = screen.getByRole('dialog', { name: 'Review changes' });
    expect(review).toHaveTextContent(
      /S3 bucketCurrent valuearchive-bucketNew valueexample-archives/,
    );
    expect(review).toHaveTextContent(
      'The bucket cannot be changed after the first checkpoint or environment snapshot is stored there.',
    );
    expect(onSave).not.toHaveBeenCalled();
    applyChanges(review);
    expect(onSave).toHaveBeenCalledTimes(1);
    expect(onSave.mock.calls[0][0].s3_uri).toBe('s3://example-archives/cloud-agent/sandbox');
  });

  describe('a refused bucket change', () => {
    const refusal = {
      bucket: 'example-archives',
      message: 'The archive bucket cannot be changed: 1 environment snapshot is stored there.',
      revision: 7,
    };

    /** The card at revision 7, its draft naming `bucket`, then told the change was refused. */
    function refused(bucket = 'example-archives', over: Partial<SandboxArchiveSettings> = {}) {
      const view = edit(
        <SandboxArchiveSettingsCard settings={settings(over)} busy={false} onSave={saving()} />,
      );
      fireEvent.change(screen.getByLabelText('S3 bucket'), { target: { value: bucket } });
      view.rerender(
        <SandboxArchiveSettingsCard
          settings={settings(over)}
          busy={false}
          refusal={refusal}
          onSave={vi.fn()}
        />,
      );
      return { ...view, field: screen.getByLabelText('S3 bucket') };
    }

    it('is said beside the bucket while the draft still names it', () => {
      const { field } = refused();

      expect(field).toHaveAttribute('aria-invalid', 'true');
      expect(field).toHaveAccessibleDescription(expect.stringContaining(refusal.message));
      expect(screen.getByRole('alert')).toHaveTextContent(refusal.message);

      // Another bucket is a new request; the refusal was about this one.
      fireEvent.change(field, { target: { value: 'example-archives-2' } });
      expect(field).toHaveAttribute('aria-invalid', 'false');
      expect(screen.queryByRole('alert')).not.toBeInTheDocument();
      // Back at the refused bucket, the refusal applies again.
      fireEvent.change(field, { target: { value: 'example-archives' } });
      expect(screen.getByRole('alert')).toHaveTextContent(refusal.message);
    });

    it('stays when the draft turns archives off, which does not free the bucket', () => {
      const { field } = refused('example-archives', { enabled: true });

      fireEvent.click(screen.getByLabelText('Enable sandbox archives'));

      expect(screen.getByLabelText('Enable sandbox archives')).not.toBeChecked();
      expect(field).toHaveAttribute('aria-invalid', 'true');
      expect(screen.getByRole('alert')).toHaveTextContent(refusal.message);
    });

    it('goes once the refused bucket is the saved one', () => {
      const { field, rerender } = refused();

      // Another administrator saved that bucket since.
      rerender(
        <SandboxArchiveSettingsCard
          settings={settings({ s3_uri: 's3://example-archives/cloud-agent/sandbox', revision: 8 })}
          busy={false}
          refusal={refusal}
          onSave={vi.fn()}
        />,
      );

      expect(field).toHaveValue('example-archives');
      expect(field).toHaveAttribute('aria-invalid', 'false');
      expect(screen.queryByText(refusal.message)).not.toBeInTheDocument();
    });
  });

  it.each([
    'ab',
    'a'.repeat(64),
    '-archives',
    'archives-',
    'example..archives',
    'example.-archives',
    'example-.archives',
    '192.168.5.4',
    // Prefixes and suffixes S3 reserves for names it gives out itself.
    'xn--archives',
    'sthree-archives',
    'amzn-s3-demo-archives',
    'archives-s3alias',
    'archives--ol-s3',
    'archives.mrap',
    'archives--x-s3',
    'archives--table-s3',
  ])('refuses %s as a bucket name, as S3 does', (bucket) => {
    const onSave = saving();
    edit(<SandboxArchiveSettingsCard settings={settings()} busy={false} onSave={onSave} />);

    fireEvent.change(screen.getByLabelText('S3 bucket'), { target: { value: bucket } });
    save();

    expect(screen.getByLabelText('S3 bucket')).toHaveAttribute('aria-invalid', 'true');
    expect(onSave).not.toHaveBeenCalled();
  });

  it('requires region, owner, and a customer-managed KMS key before enabling', () => {
    const onSave = saving();
    edit(
      <SandboxArchiveSettingsCard
        settings={settings({ region: '', kms_key_arn: '', expected_bucket_owner: '' })}
        busy={false}
        onSave={onSave}
      />,
    );

    fireEvent.click(screen.getByLabelText('Enable sandbox archives'));
    save();

    expect(screen.getByText('Enter the AWS region.')).toBeInTheDocument();
    expect(screen.getByText('Enter the expected bucket owner.')).toBeInTheDocument();
    expect(screen.getByText('Enter the customer-managed KMS key ARN.')).toBeInTheDocument();
    expect(onSave).not.toHaveBeenCalled();
  });

  it('saves an access key without a bucket owner or KMS key, and never shows the secret', () => {
    const onSave = saving();
    edit(
      <SandboxArchiveSettingsCard
        settings={settings({ region: 'us-east-1', kms_key_arn: '', expected_bucket_owner: '' })}
        busy={false}
        onSave={onSave}
      />,
    );

    fireEvent.change(screen.getByLabelText('AWS access key ID'), {
      target: { value: 'AKIAIOSFODNN7EXAMPLE' },
    });
    fireEvent.change(screen.getByLabelText('AWS secret access key'), {
      target: { value: 'wJalrXUtnFEMI/K7MDENG/bPxRfiCYEXAMPLEKEY' },
    });
    fireEvent.click(screen.getByLabelText('Enable sandbox archives'));
    fireEvent.click(screen.getByRole('button', { name: `Review ${CARD} changes` }));
    const review = screen.getByRole('dialog', { name: 'Review changes' });
    expect(review).toHaveTextContent('4 changes');
    expect(review).toHaveTextContent(/Enable sandbox archivesCurrent valueOffNew valueOn/);
    expect(review).toHaveTextContent(/Save restorable checkpointsCurrent valueOffNew valueOn/);
    expect(review).toHaveTextContent(
      /AWS access key IDCurrent value\(empty\)New valueAKIAIOSFODNN7EXAMPLE/,
    );
    expect(review).toHaveTextContent(
      /AWS secret access keyCurrent valueNot configuredNew valueNew secret · hidden/,
    );
    expect(review).not.toHaveTextContent('wJalrXUtnFEMI');
    applyChanges(review);

    expect(onSave).toHaveBeenCalledWith({
      enabled: true,
      s3_uri: 's3://archive-bucket/cloud-agent/sandbox',
      checkpoints_enabled: true,
      region: 'us-east-1',
      kms_key_arn: '',
      expected_bucket_owner: '',
      aws_access_key_id: 'AKIAIOSFODNN7EXAMPLE',
      aws_secret_access_key: 'wJalrXUtnFEMI/K7MDENG/bPxRfiCYEXAMPLEKEY',
      max_archive_bytes: 2_147_483_648,
      multipart_threshold_bytes: 8_388_608,
      multipart_part_bytes: 8_388_608,
      revision: 7,
    });
  });

  it('keeps upload edits visible and saves them with all mutable values and the revision', () => {
    const onSave = saving();
    edit(<SandboxArchiveSettingsCard settings={settings()} busy={false} onSave={onSave} />);

    const maximum = screen.getByLabelText('Maximum archive bytes');
    fireEvent.click(screen.getByText('Advanced'));
    expect(maximum).toBeVisible();
    fireEvent.change(maximum, { target: { value: '1073741824' } });
    // An unsaved limit keeps its section open.
    fireEvent.click(screen.getByText('Advanced'));

    expect(screen.getByLabelText('Maximum archive bytes')).toBe(maximum);
    expect(maximum).toBeVisible();
    expect(maximum).toHaveValue(1_073_741_824);
    fireEvent.click(screen.getByLabelText('Enable sandbox archives'));
    save();

    expect(onSave).toHaveBeenCalledWith({
      enabled: true,
      s3_uri: 's3://archive-bucket/cloud-agent/sandbox',
      checkpoints_enabled: true,
      region: 'us-east-1',
      kms_key_arn: KMS_ARN,
      expected_bucket_owner: '123456789012',
      aws_access_key_id: '',
      aws_secret_access_key: '',
      max_archive_bytes: 1_073_741_824,
      multipart_threshold_bytes: 8_388_608,
      multipart_part_bytes: 8_388_608,
      revision: 7,
    });
    expect(onSave.mock.calls[0][0]).not.toHaveProperty('aws_secret_access_key_configured');
  });

  it('requires the KMS region and account to match the related fields', () => {
    const onSave = saving();
    edit(
      <SandboxArchiveSettingsCard
        settings={settings({ enabled: true })}
        busy={false}
        onSave={onSave}
      />,
    );

    fireEvent.change(screen.getByLabelText('AWS region'), { target: { value: 'us-west-2' } });
    save();
    expect(
      screen.getByText('The KMS key region must match the archive region.'),
    ).toBeInTheDocument();

    fireEvent.change(screen.getByLabelText('AWS region'), { target: { value: 'us-east-1' } });
    fireEvent.change(screen.getByLabelText('Expected bucket owner'), {
      target: { value: '210987654321' },
    });
    save();
    expect(
      screen.getByText('The KMS key account must match the expected bucket owner.'),
    ).toBeInTheDocument();
    expect(onSave).not.toHaveBeenCalled();
  });

  it('enforces integer byte bounds and keeps the multipart threshold within the archive limit', () => {
    const onSave = saving();
    edit(<SandboxArchiveSettingsCard settings={settings()} busy={false} onSave={onSave} />);

    fireEvent.change(screen.getByLabelText('Maximum archive bytes'), {
      target: { value: '100' },
    });
    fireEvent.change(screen.getByLabelText('Multipart threshold bytes'), {
      target: { value: '101' },
    });
    fireEvent.change(screen.getByLabelText('Multipart part bytes'), {
      target: { value: '5242879' },
    });
    save();

    expect(screen.getByText('Enter a whole number from 1 to 100.')).toBeInTheDocument();
    expect(screen.getByText('Enter a whole number from 5242880 to 67108864.')).toBeInTheDocument();
    expect(screen.getByLabelText('Maximum archive bytes')).toBeVisible();
    expect(onSave).not.toHaveBeenCalled();

    save();
    expect(screen.getByLabelText('Maximum archive bytes')).toBeVisible();
    expect(onSave).not.toHaveBeenCalled();
  });

  it('has nothing to review for a draft that only rewrites a saved value', () => {
    edit(<SandboxArchiveSettingsCard settings={settings()} busy={false} onSave={saving()} />);
    const maximum = screen.getByLabelText('Maximum archive bytes');
    fireEvent.change(maximum, { target: { value: '02147483648' } });

    expect(screen.getByText('No changes yet')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: `Review ${CARD} changes` })).toBeDisabled();
    // Nor does Enter in a field open an empty review.
    fireEvent.submit(maximum.closest('form')!);
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
  });

  it('keeps an unsaved draft while a failed parent save toggles busy state', () => {
    const current = settings();
    const view = edit(
      <SandboxArchiveSettingsCard settings={current} busy={false} onSave={vi.fn()} />,
    );
    fireEvent.change(screen.getByLabelText('AWS region'), { target: { value: 'us-west-2' } });

    view.rerender(<SandboxArchiveSettingsCard settings={current} busy onSave={vi.fn()} />);
    view.rerender(<SandboxArchiveSettingsCard settings={current} busy={false} onSave={vi.fn()} />);

    expect(screen.getByLabelText('AWS region')).toHaveValue('us-west-2');
  });

  it('preserves a draft when another admin advances the revision', () => {
    const current = settings();
    const view = edit(
      <SandboxArchiveSettingsCard settings={current} busy={false} onSave={vi.fn()} />,
    );
    fireEvent.change(screen.getByLabelText('Maximum archive bytes'), {
      target: { value: '1073741824' },
    });

    view.rerender(
      <SandboxArchiveSettingsCard
        settings={settings({ revision: 8, max_archive_bytes: 536_870_912 })}
        busy={false}
        onSave={vi.fn()}
      />,
    );

    expect(screen.getByLabelText('Maximum archive bytes')).toHaveValue(1_073_741_824);
    expect(screen.getByRole('alert')).toHaveTextContent(
      'These settings changed while you were editing',
    );
    expect(screen.getByRole('button', { name: `Review ${CARD} changes` })).toBeDisabled();

    fireEvent.click(
      screen.getByRole('button', { name: 'Discard the draft and load the latest settings' }),
    );
    expect(screen.getByLabelText('Maximum archive bytes')).toHaveValue(536_870_912);
    expect(screen.queryByRole('alert')).not.toBeInTheDocument();
  });

  it('refreshes a clean editor when a newer revision arrives', async () => {
    const view = render(
      <SandboxArchiveSettingsCard settings={settings()} busy={false} onSave={vi.fn()} />,
    );

    view.rerender(
      <SandboxArchiveSettingsCard
        settings={settings({ revision: 8, max_archive_bytes: 536_870_912 })}
        busy={false}
        onSave={vi.fn()}
      />,
    );

    await waitFor(() =>
      expect(screen.getByLabelText('Maximum archive bytes')).toHaveValue(536_870_912),
    );
  });

  it('turns checkpoints on with archives by default and lets an administrator opt out', () => {
    const onSave = saving();
    edit(<SandboxArchiveSettingsCard settings={settings()} busy={false} onSave={onSave} />);

    const checkpoints = screen.getByLabelText('Save restorable checkpoints');
    expect(checkpoints).toBeDisabled();
    expect(checkpoints).not.toBeChecked();

    fireEvent.click(screen.getByLabelText('Enable sandbox archives'));
    expect(checkpoints).toBeEnabled();
    expect(checkpoints).toBeChecked();
    fireEvent.click(checkpoints);
    save();

    expect(onSave).toHaveBeenCalledWith(
      expect.objectContaining({ enabled: true, checkpoints_enabled: false }),
    );
  });

  it('keeps a saved opt-out and never saves checkpoints without archives', () => {
    const onSave = saving();
    edit(
      <SandboxArchiveSettingsCard
        settings={settings({ enabled: true, checkpoints_enabled: false })}
        busy={false}
        onSave={onSave}
      />,
    );

    expect(screen.getByLabelText('Save restorable checkpoints')).not.toBeChecked();
    fireEvent.click(screen.getByLabelText('Enable sandbox archives'));
    save();

    expect(onSave).toHaveBeenCalledWith(
      expect.objectContaining({ enabled: false, checkpoints_enabled: false }),
    );
  });
});
