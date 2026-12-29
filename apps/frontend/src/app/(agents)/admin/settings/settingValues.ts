/** Whether S3 accepts `bucket` as the name of a general purpose bucket. */
export function isS3BucketName(bucket: string): boolean {
  return (
    /^[a-z0-9][a-z0-9.-]{1,61}[a-z0-9]$/.test(bucket) &&
    !/^\d{1,3}(?:\.\d{1,3}){3}$/.test(bucket) &&
    !/\.\.|\.-|-\./.test(bucket) &&
    // Prefixes and suffixes S3 reserves for names it gives out itself.
    !/^(?:xn--|sthree-|amzn-s3-demo-)/.test(bucket) &&
    !/(?:-s3alias|--ol-s3|\.mrap|--x-s3|--table-s3)$/.test(bucket)
  );
}

interface SettingOption {
  value: string;
  label: string;
}

// Names for choices whose values are internal names. The server keeps a value saved before it
// listed the choices, so a saved one outside this list stays selectable.
const NAMED_OPTIONS = new Map<string, SettingOption[]>([
  [
    'accounts.email_provider',
    [
      { value: 'smtp', label: 'SMTP' },
      { value: 'tencent_ses', label: 'Tencent SES' },
    ],
  ],
]);

export const namedOptions = (key: string): SettingOption[] | undefined => NAMED_OPTIONS.get(key);
