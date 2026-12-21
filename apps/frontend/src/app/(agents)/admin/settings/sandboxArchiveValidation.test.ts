import { describe, expect, it } from 'vitest';

import {
  parseByteCount,
  validateSandboxArchiveSettings,
  type Draft,
  type DraftErrors,
} from './sandboxArchiveValidation';

const KMS_ARN = 'arn:aws:kms:us-east-1:123456789012:key/00000000-0000-0000-0000-000000000000';
const ACCESS_KEY_ID = 'AKIAIOSFODNN7EXAMPLE';
const SECRET_ACCESS_KEY = 'wJalrXUtnFEMI/K7MDENG/bPxRfiCYEXAMPLEKEY';

/** A draft that enables archives through the workload identity and saves as it is. */
function draft(over: Partial<Draft> = {}): Draft {
  return {
    enabled: true,
    checkpointsEnabled: true,
    bucket: 'archive-bucket',
    region: 'us-east-1',
    kmsKeyArn: KMS_ARN,
    expectedBucketOwner: '123456789012',
    awsAccessKeyId: '',
    awsSecretAccessKey: '',
    maxArchiveBytes: '2147483648',
    multipartThresholdBytes: '8388608',
    multipartPartBytes: '8388608',
    ...over,
  };
}

/** The errors a draft is refused with; empty when it saves. */
function errorsOf(
  over: Partial<Draft>,
  saved?: { accessKeyId: string; secretConfigured: boolean },
): DraftErrors {
  const result = validateSandboxArchiveSettings(draft(over), 7, saved);
  return 'errors' in result ? result.errors : {};
}

describe('validateSandboxArchiveSettings', () => {
  it('saves a complete draft with the bucket under its fixed prefix and the revision', () => {
    const result = validateSandboxArchiveSettings(draft(), 7);

    expect(result).toEqual({
      update: {
        enabled: true,
        s3_uri: 's3://archive-bucket/cloud-agent/sandbox',
        checkpoints_enabled: true,
        region: 'us-east-1',
        kms_key_arn: KMS_ARN,
        expected_bucket_owner: '123456789012',
        aws_access_key_id: '',
        aws_secret_access_key: '',
        max_archive_bytes: 2_147_483_648,
        multipart_threshold_bytes: 8_388_608,
        multipart_part_bytes: 8_388_608,
        revision: 7,
      },
    });
    // The request body lists its fields in this order.
    expect(Object.keys('update' in result ? result.update : {})).toEqual([
      'enabled',
      's3_uri',
      'checkpoints_enabled',
      'region',
      'kms_key_arn',
      'expected_bucket_owner',
      'aws_access_key_id',
      'aws_secret_access_key',
      'max_archive_bytes',
      'multipart_threshold_bytes',
      'multipart_part_bytes',
      'revision',
    ]);
  });

  it('never saves checkpoints without archives', () => {
    for (const [over, checkpoints] of [
      [{ enabled: true, checkpointsEnabled: true }, true],
      [{ enabled: true, checkpointsEnabled: false }, false],
      [{ enabled: false, checkpointsEnabled: true }, false],
    ] as const) {
      const result = validateSandboxArchiveSettings(draft(over), 7);
      expect('update' in result && result.update.checkpoints_enabled).toBe(checkpoints);
    }
  });

  it('saves a disabled draft without a region, bucket owner or KMS key', () => {
    expect(
      errorsOf({ enabled: false, region: '', expectedBucketOwner: '', kmsKeyArn: '' }),
    ).toEqual({});
  });

  it('refuses a bucket name S3 refuses', () => {
    for (const bucket of ['', 'ab', 'Example_Archives']) {
      expect(errorsOf({ bucket })).toEqual({
        bucket: 'Enter an S3 bucket name: 3 to 63 lowercase letters, digits, dots or hyphens.',
      });
    }
  });

  it('checks the region: required while enabled, without outer spaces, at most 128 characters', () => {
    expect(errorsOf({ region: '' }).region).toBe('Enter the AWS region.');
    expect(errorsOf({ enabled: false, region: '' }).region).toBeUndefined();
    for (const region of [' us-east-1', 'us-east-1 ', ' ']) {
      expect(errorsOf({ region }).region).toBe('Remove leading or trailing spaces.');
      expect(errorsOf({ enabled: false, region }).region).toBe(
        'Remove leading or trailing spaces.',
      );
    }
    expect(errorsOf({ region: 'r'.repeat(128) }).region).toBeUndefined();
    expect(errorsOf({ region: 'r'.repeat(129) }).region).toBe(
      'Enter a region of at most 128 characters.',
    );
  });

  describe('the access key', () => {
    it('saves a 20-character key ID with a 40-character secret', () => {
      expect(
        errorsOf({ awsAccessKeyId: ACCESS_KEY_ID, awsSecretAccessKey: SECRET_ACCESS_KEY }),
      ).toEqual({});
      expect(
        errorsOf({
          awsAccessKeyId: '0123456789ABCDEFGHIJ',
          awsSecretAccessKey: `${'/+='.repeat(13)}a`,
        }),
      ).toEqual({});
    });

    it('refuses a key ID that is not 20 capital letters or digits', () => {
      for (const awsAccessKeyId of [
        ACCESS_KEY_ID.slice(1),
        `${ACCESS_KEY_ID}X`,
        ACCESS_KEY_ID.toLowerCase(),
      ]) {
        expect(errorsOf({ awsAccessKeyId, awsSecretAccessKey: SECRET_ACCESS_KEY })).toEqual({
          awsAccessKeyId: 'Enter a 20-character AWS access key ID.',
        });
      }
    });

    it('refuses a secret that is not 40 characters of its alphabet', () => {
      for (const awsSecretAccessKey of [
        '',
        SECRET_ACCESS_KEY.slice(1),
        `${SECRET_ACCESS_KEY}A`,
        `${SECRET_ACCESS_KEY.slice(1)}-`,
      ]) {
        expect(errorsOf({ awsAccessKeyId: ACCESS_KEY_ID, awsSecretAccessKey })).toEqual({
          awsSecretAccessKey: 'Enter the AWS secret access key.',
        });
      }
    });

    it('asks for the key ID beside a secret', () => {
      expect(errorsOf({ awsSecretAccessKey: SECRET_ACCESS_KEY })).toEqual({
        awsAccessKeyId: 'Enter the AWS access key ID.',
      });
      // The secret is checked first, so its error comes first.
      expect(Object.entries(errorsOf({ awsSecretAccessKey: 'short' }))).toEqual([
        ['awsSecretAccessKey', 'Enter the AWS secret access key.'],
        ['awsAccessKeyId', 'Enter the AWS access key ID.'],
      ]);
    });

    it('keeps the saved secret while the saved key ID stays and the secret is blank', () => {
      const saved = { accessKeyId: ACCESS_KEY_ID, secretConfigured: true };
      const kept = validateSandboxArchiveSettings(
        draft({ awsAccessKeyId: ACCESS_KEY_ID, expectedBucketOwner: '', kmsKeyArn: '' }),
        7,
        saved,
      );
      expect(kept).toMatchObject({
        update: { aws_access_key_id: ACCESS_KEY_ID, aws_secret_access_key: '' },
      });

      const secretError = { awsSecretAccessKey: 'Enter the AWS secret access key.' };
      // Another key ID needs its own secret.
      expect(errorsOf({ awsAccessKeyId: '0123456789ABCDEFGHIJ' }, saved)).toEqual(secretError);
      // So does the saved key ID when no secret is stored for it.
      expect(
        errorsOf({ awsAccessKeyId: ACCESS_KEY_ID }, { ...saved, secretConfigured: false }),
      ).toEqual(secretError);
      // A new secret replaces the saved one and is checked.
      expect(
        errorsOf({ awsAccessKeyId: ACCESS_KEY_ID, awsSecretAccessKey: 'short' }, saved),
      ).toEqual(secretError);
      // Without a key ID nothing is kept, and nothing is asked for.
      expect(errorsOf({}, { accessKeyId: '', secretConfigured: true })).toEqual({});
    });

    it('replaces the bucket owner and KMS key only when it is complete', () => {
      const withoutOwnerOrKey = { expectedBucketOwner: '', kmsKeyArn: '' };
      expect(
        errorsOf({
          ...withoutOwnerOrKey,
          awsAccessKeyId: ACCESS_KEY_ID,
          awsSecretAccessKey: SECRET_ACCESS_KEY,
        }),
      ).toEqual({});
      expect(
        errorsOf(
          { ...withoutOwnerOrKey, awsAccessKeyId: ACCESS_KEY_ID },
          { accessKeyId: ACCESS_KEY_ID, secretConfigured: true },
        ),
      ).toEqual({});
      expect(
        errorsOf({
          ...withoutOwnerOrKey,
          awsAccessKeyId: ACCESS_KEY_ID.slice(1),
          awsSecretAccessKey: SECRET_ACCESS_KEY,
        }),
      ).toEqual({
        awsAccessKeyId: 'Enter a 20-character AWS access key ID.',
        expectedBucketOwner: 'Enter the expected bucket owner.',
        kmsKeyArn: 'Enter the customer-managed KMS key ARN.',
      });
      expect(errorsOf({ ...withoutOwnerOrKey, awsAccessKeyId: ACCESS_KEY_ID })).toEqual({
        awsSecretAccessKey: 'Enter the AWS secret access key.',
        expectedBucketOwner: 'Enter the expected bucket owner.',
        kmsKeyArn: 'Enter the customer-managed KMS key ARN.',
      });
    });
  });

  it('checks the expected bucket owner: required while enabled, then 12 digits', () => {
    expect(errorsOf({ expectedBucketOwner: '' }).expectedBucketOwner).toBe(
      'Enter the expected bucket owner.',
    );
    expect(
      errorsOf({ enabled: false, expectedBucketOwner: '' }).expectedBucketOwner,
    ).toBeUndefined();
    for (const expectedBucketOwner of ['12345678901', '1234567890123', '12345678901a']) {
      expect(errorsOf({ expectedBucketOwner }).expectedBucketOwner).toBe(
        'Enter a 12-digit AWS account ID.',
      );
      expect(
        errorsOf({
          expectedBucketOwner,
          awsAccessKeyId: ACCESS_KEY_ID,
          awsSecretAccessKey: SECRET_ACCESS_KEY,
        }).expectedBucketOwner,
      ).toBe('Enter a 12-digit AWS account ID.');
    }
  });

  describe('the KMS key', () => {
    it('is required while enabled', () => {
      expect(errorsOf({ kmsKeyArn: '' })).toEqual({
        kmsKeyArn: 'Enter the customer-managed KMS key ARN.',
      });
      expect(errorsOf({ enabled: false, kmsKeyArn: '' })).toEqual({});
    });

    it('is a key ARN of at most 2048 characters', () => {
      const prefix = 'arn:aws:kms:us-east-1:123456789012:key/';
      expect(errorsOf({ kmsKeyArn: `${prefix}${'k'.repeat(2048 - prefix.length)}` })).toEqual({});
      expect(errorsOf({ kmsKeyArn: `${prefix}${'k'.repeat(2049 - prefix.length)}` })).toEqual({
        kmsKeyArn: 'Enter a KMS key ARN of at most 2048 characters.',
      });
      expect(errorsOf({ kmsKeyArn: 'x'.repeat(2049) })).toEqual({
        kmsKeyArn: 'Enter a KMS key ARN of at most 2048 characters.',
      });
      for (const kmsKeyArn of [
        'arn:aws:kms:us-east-1:123456789012:alias/archives',
        '00000000-0000-0000-0000-000000000000',
        'arn:aws:kms:us-east-1:12345678901:key/0000',
        ` ${KMS_ARN}`,
      ]) {
        expect(errorsOf({ kmsKeyArn })).toEqual({
          kmsKeyArn: 'Enter a KMS key ARN ending in key/<key-id>; aliases are not accepted.',
        });
      }
      // Any partition.
      expect(errorsOf({ kmsKeyArn: 'arn:aws-cn:kms:us-east-1:123456789012:key/0000' })).toEqual({});
    });

    it('is in the archive region and the bucket owner account, region first', () => {
      const regionError = { kmsKeyArn: 'The KMS key region must match the archive region.' };
      const accountError = {
        kmsKeyArn: 'The KMS key account must match the expected bucket owner.',
      };
      expect(errorsOf({ region: 'us-west-2' })).toEqual(regionError);
      expect(errorsOf({ expectedBucketOwner: '210987654321' })).toEqual(accountError);
      expect(errorsOf({ region: 'us-west-2', expectedBucketOwner: '210987654321' })).toEqual(
        regionError,
      );
      // A blank region or owner has nothing to match.
      expect(errorsOf({ enabled: false, region: '' })).toEqual({});
      expect(errorsOf({ enabled: false, expectedBucketOwner: '' })).toEqual({});
      // A region with outer spaces is still compared as typed.
      expect(errorsOf({ region: 'us-east-1 ' })).toEqual({
        region: 'Remove leading or trailing spaces.',
        ...regionError,
      });
    });
  });

  describe('the upload limits', () => {
    const maxError = 'Enter a whole number from 1 to 4294967296.';
    const partError = 'Enter a whole number from 5242880 to 67108864.';

    it('take the maximum archive size from 1 byte through 4 GiB', () => {
      expect(
        errorsOf({ maxArchiveBytes: '1', multipartThresholdBytes: '1' }).maxArchiveBytes,
      ).toBeUndefined();
      expect(errorsOf({ maxArchiveBytes: '4294967296' })).toEqual({});
      for (const maxArchiveBytes of ['0', '4294967297', '', ' ', '1.5', '-1', 'abc']) {
        expect(errorsOf({ maxArchiveBytes }).maxArchiveBytes).toBe(maxError);
      }
    });

    it('keep the multipart threshold within the archive size and 64 MiB', () => {
      expect(errorsOf({ maxArchiveBytes: '100', multipartThresholdBytes: '100' })).toEqual({});
      expect(errorsOf({ maxArchiveBytes: '100', multipartThresholdBytes: '101' })).toEqual({
        multipartThresholdBytes: 'Enter a whole number from 1 to 100.',
      });
      expect(errorsOf({ multipartThresholdBytes: '67108864' })).toEqual({});
      expect(errorsOf({ multipartThresholdBytes: '67108865' })).toEqual({
        multipartThresholdBytes: 'Enter a whole number from 1 to 67108864.',
      });
      expect(errorsOf({ multipartThresholdBytes: '0' })).toEqual({
        multipartThresholdBytes: 'Enter a whole number from 1 to 67108864.',
      });
      // Without a valid archive size, 64 MiB is the bound.
      expect(errorsOf({ maxArchiveBytes: '', multipartThresholdBytes: '67108865' })).toEqual({
        maxArchiveBytes: maxError,
        multipartThresholdBytes: 'Enter a whole number from 1 to 67108864.',
      });
    });

    it('take the part size from 5 MiB through 64 MiB', () => {
      expect(errorsOf({ multipartPartBytes: '5242880' })).toEqual({});
      expect(errorsOf({ multipartPartBytes: '67108864' })).toEqual({});
      for (const multipartPartBytes of ['5242879', '67108865', '']) {
        expect(errorsOf({ multipartPartBytes })).toEqual({ multipartPartBytes: partError });
      }
    });

    it('fit the largest archive in the smallest parts within 10,000 parts', () => {
      // 4 GiB in 5 MiB parts is 820 parts, so the parts error cannot arise
      // within these bounds.
      expect(errorsOf({ maxArchiveBytes: '4294967296', multipartPartBytes: '5242880' })).toEqual(
        {},
      );
    });
  });

  it('names every field it refuses in the order of the form', () => {
    const errors = errorsOf({
      bucket: 'x',
      region: ' us-east-1',
      awsAccessKeyId: 'short',
      awsSecretAccessKey: 'short',
      expectedBucketOwner: 'owner',
      kmsKeyArn: 'alias/archives',
      maxArchiveBytes: '0',
      multipartThresholdBytes: '0',
      multipartPartBytes: '0',
    });

    expect(Object.keys(errors)).toEqual([
      'bucket',
      'region',
      'awsAccessKeyId',
      'awsSecretAccessKey',
      'expectedBucketOwner',
      'kmsKeyArn',
      'maxArchiveBytes',
      'multipartThresholdBytes',
      'multipartPartBytes',
    ]);
  });
});

describe('parseByteCount', () => {
  it('reads a whole number within its bounds', () => {
    expect(parseByteCount('5', 5, 10)).toEqual({ ok: true, value: 5 });
    expect(parseByteCount('10', 5, 10)).toEqual({ ok: true, value: 10 });
  });

  it('names the bounds when it refuses a value', () => {
    for (const raw of ['4', '11', '', '  ', '7.5', 'seven']) {
      expect(parseByteCount(raw, 5, 10)).toEqual({
        ok: false,
        error: 'Enter a whole number from 5 to 10.',
      });
    }
    // Past 2^53 a number is not read exactly.
    expect(parseByteCount('9007199254740993', 1, 2 ** 60)).toEqual({
      ok: false,
      error: `Enter a whole number from 1 to ${2 ** 60}.`,
    });
  });
});
