'use client';

import { Select } from '@/components/ui/Select';
import type { ComputeConnection } from '@/lib/api/compute';

/**
 * The one saved SSH key every new server of a provider signs in with. The node
 * is given its public half, so no other key is set: Add server shows this one
 * and never asks for a key. Keys are added under Accounts & SSH keys.
 */
export default function SignInKeyField({
  id,
  providerLabel,
  keys,
  value,
  onChange,
}: {
  id: string;
  providerLabel: string;
  /** The saved SSH keys. */
  keys: ComputeConnection[];
  value: string;
  onChange: (value: string) => void;
}) {
  const named = keys.some((key) => key.id === value);
  return (
    <label className="block max-w-xl space-y-2 text-sm">
      <span className="font-medium">Sign-in SSH key</span>
      <Select
        id={id}
        aria-label={`${providerLabel} sign-in SSH key`}
        className="ui-input min-h-11 w-full"
        value={value}
        onValueChange={onChange}
        options={[
          { value: '', label: keys.length ? 'Select a saved SSH key' : 'No SSH key is saved yet' },
          ...(value && !named ? [{ value, label: 'A key that is no longer saved' }] : []),
          ...keys.map((key) => ({ value: key.id, label: key.name })),
        ]}
      />
      <span className="block text-xs text-gray-500 dark:text-gray-400">
        Every new {providerLabel} server signs in with this key, and each new node is given its
        public half. Add keys under Accounts &amp; SSH keys above.
      </span>
    </label>
  );
}
