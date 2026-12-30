'use client';

import { createContext, useContext, useEffect, useRef } from 'react';

import { sectionOf, type Addressed } from './settingsInForms';

/** The setting in the address on screen, for the forms under it. */
export const AddressedSetting = createContext<Addressed | null>(null);

const PROVIDERS: Record<string, string> = { cloudlab: 'CloudLab', chameleon: 'Chameleon' };

/** What the forms call each setting, with what stands before it left out for a provider's. */
const LABELS: Record<string, string> = {
  ssh_connection_id: 'SSH key',
  project: 'CloudLab project',
  group: 'Project group (optional)',
  duration: 'Initial duration (hours)',
  node_types: 'Preferred node types (top to bottom)',
  profile_project: 'Template project',
  profile_name: 'Template name',
  node_type_binding: 'Node type profile parameter',
  bindings: 'Profile parameters (JSON object)',
  image: 'Image',
  flavor: 'Flavor',
  network: 'Network',
  public_network: 'Floating IP network',
  provider_id: 'Provider',
  min_hosts: 'Minimum hosts',
  max_hosts: 'Maximum hosts',
  scale_down_enabled: 'Allow guarded scale-down',
  scale_up_sustain_seconds: 'Scale-up sustain (seconds)',
  scale_down_idle_seconds: 'Scale-down idle (seconds)',
  cooldown_seconds: 'Decision cooldown (seconds)',
  'renewal_policy.enabled': 'Request renewal automatically',
  'renewal_policy.reason': 'Renewal reason',
  'renewal_policy.renew_before_seconds': 'Request before expiry (minutes)',
  'renewal_policy.extend_to_horizon_seconds': 'Extend ahead of now (minutes)',
  'renewal_policy.move_out_before_seconds':
    'Move sandboxes to other servers before expiry (minutes, 0 = never)',
  'renewal_policy.stop_new_groups_before_seconds': 'Stop new sandboxes before expiry (minutes)',
  'renewal_policy.stop_claims_before_seconds': 'Stop all new turns before expiry (minutes)',
  deployment_profiles: 'Deployment profiles',
  sandbox_storage_path: 'Sandbox storage path (optional)',
};

/** What the form of `provider` calls `key`. One of another provider goes to the choice of it. */
function labelOf(key: string, provider: string) {
  const [first, ...rest] = key.split('.');
  if (PROVIDERS[first] && first !== provider) return LABELS.provider_id;
  const own = PROVIDERS[first] ? rest.join('.') : key;
  const byProvider: Record<string, string> = {
    enabled: `Enable ${PROVIDERS[provider]} auto-scaling`,
    connection_id: `Verified ${PROVIDERS[provider]} account`,
    ssh_username: `${PROVIDERS[provider]} SSH user`,
  };
  return byProvider[own] ?? LABELS[own];
}

/** The focus goes to the control named `label`, or to its name where it takes none. */
function focusOn(section: string, label: string | undefined) {
  const names = document.getElementById(section)?.querySelectorAll<HTMLElement>('label, legend');
  const name = [...(names ?? [])].find((one) => one.textContent?.trim() === label);
  if (!name) return;
  const control =
    name instanceof HTMLLabelElement
      ? name.control
      : name.parentElement?.querySelector<HTMLElement>('input:enabled');
  const target = control && !control.matches(':disabled') ? control : name;
  if (target === name) name.tabIndex = -1;
  target.focus({ preventScroll: true });
  target.scrollIntoView?.({ block: 'center' });
}

/** Opens the form in `section` as a link leads to a setting in it, and goes to its control. */
export function useAddressedControl(
  section: string,
  {
    ready,
    open,
    provider = '',
  }: {
    /** Its fields are there. */
    ready: boolean;
    open?: () => void;
    provider?: string;
  },
) {
  const addressed = useContext(AddressedSetting);
  const shown = useRef<Addressed | null>(null);
  const latest = useRef({ open, provider });
  latest.current = { open, provider };
  useEffect(() => {
    if (!ready || !addressed || shown.current === addressed) return;
    if (sectionOf(addressed) !== section) return;
    shown.current = addressed;
    latest.current.open?.();
    // The fields take the focus once this render commits.
    requestAnimationFrame(() => focusOn(section, labelOf(addressed.key, latest.current.provider)));
  }, [addressed, ready, section]);
}
