import { fireEvent, within } from '@testing-library/react';

import type { RenewalPolicy, ServerCheck } from '@/lib/api/compute';

export function renewalPolicy(overrides: Partial<RenewalPolicy> = {}): RenewalPolicy {
  return {
    enabled: false,
    renew_before_seconds: 3600,
    extend_to_horizon_seconds: 14400,
    stop_new_groups_before_seconds: 1800,
    stop_claims_before_seconds: 300,
    move_out_before_seconds: 7200,
    reason: '',
    rotation_enabled: false,
    max_node_age_seconds: 604800,
    node_types: [],
    node_type_binding: 'phystype',
    ...overrides,
  };
}

export function passingCheck(overrides: Partial<ServerCheck> = {}): ServerCheck {
  return {
    ready: true,
    reachable: true,
    operating_system: 'ubuntu:24.04',
    architecture: 'x86_64',
    blocked_reasons: [],
    ...overrides,
  };
}

/** Tick the box and type the server's `name`, in `scope`. */
export function confirmServerRemoval(scope: HTMLElement, name: string) {
  fireEvent.click(within(scope).getByRole('checkbox', { name: /I confirm permanent removal/ }));
  fireEvent.change(within(scope).getByLabelText('Type the server name to confirm'), {
    target: { value: name },
  });
}
