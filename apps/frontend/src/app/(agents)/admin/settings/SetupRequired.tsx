import type { MouseEvent } from 'react';

import { Callout } from '@/components/ui/Callout';
import { RetryNotice } from '@/components/ui/RetryNotice';
import type { SetupState } from '@/lib/api/adminConfiguration';

/** The keys of what is left to set up. */
export const missingIn = (setup: SetupState | undefined): ReadonlySet<string> =>
  new Set(setup?.groups.flatMap((group) => group.missing.map(({ key }) => key)));

/** In place of what is left to set up, where the settings came from a server that does not tell. */
export function SetupUnread({ reading, retry }: { reading: boolean; retry: () => Promise<void> }) {
  return (
    <RetryNotice
      className="text-sm"
      message="Could not read what is left to set up: The server does not say it."
      label="Retry"
      busy={reading}
      onRetry={() => void retry()}
    />
  );
}

/** What has to be set up before parts of the service work, with a link to each setting. */
export function SetupRequired({
  setup,
  hrefOf,
  onFollow,
}: {
  setup: SetupState | undefined;
  hrefOf: (key: string) => string;
  /** For a page that has no address for a setting. */
  onFollow?: (key: string) => void;
}) {
  if (!setup?.required) return null;
  const follow = (key: string) =>
    onFollow &&
    ((event: MouseEvent) => {
      event.preventDefault();
      onFollow(key);
    });
  return (
    <Callout role="status" className="mb-6 break-words text-sm leading-6">
      <h3 className="font-semibold">Administrator setup required</h3>
      <p className="mt-1">Complete the missing settings below to enable these features.</p>
      {setup.groups
        .filter((group) => group.needs_setup)
        .map((group) => (
          <div key={group.key} className="mt-3">
            <p className="font-medium">{group.label}</p>
            <ul className="mt-1 list-inside list-disc">
              {group.missing.map(({ key, label }) => (
                <li key={key}>
                  <a
                    className="ui-focus-ring rounded underline underline-offset-4"
                    href={hrefOf(key)}
                    onClick={follow(key)}
                  >
                    {label}
                  </a>
                </li>
              ))}
            </ul>
          </div>
        ))}
      {setup.bootstrap_missing.map(({ key, label }) => (
        <p key={key} className="mt-3">
          Ask the deployment administrator to configure {label} before saving credentials.
        </p>
      ))}
    </Callout>
  );
}
