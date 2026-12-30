// The one line that All settings says of each subject.
import type { SettingField, SettingValue } from '@/components/features/admin/values/types';
import { countOf, valueInWords } from '@/components/features/admin/values/words';
import type { CloudLabAutoscalingSnapshot } from '@/lib/api/compute';

import { listed, type Catalogue } from './catalogue';
import type { ConfigurationState } from './useConfiguration';

/** What of the summaries is not a published setting. Null until it is read. */
export interface Beside {
  servers: number | null;
  autoScaling: CloudLabAutoscalingSnapshot['policy'] | null;
}

type Values = {
  /** Undefined where this control plane has no such setting. */
  of: (key: string) => SettingValue | undefined;
  words: (key: string) => string;
  fields: SettingField[];
  beside: Beside;
};

const host = (address: string) => address.replace(/^https?:\/\//, '').replace(/\/+$/, '');

const PROVIDERS = { cloudlab: 'CloudLab', chameleon: 'Chameleon' };

const SUMMARIES: Record<string, (values: Values) => string> = {
  general: ({ of, words }) => {
    const address = host(String(of('web_base_url') ?? ''));
    return address ? `${words('site.app_name')} at ${address}` : words('site.app_name');
  },
  'sign-in': ({ of }) => {
    const approval =
      of('accounts.approval_policy') === 'domains'
        ? 'listed domains need no approval'
        : 'an administrator approves';
    return `Sign-up ${of('accounts.signup_enabled') ? 'open' : 'closed'}, ${approval}`;
  },
  messages: ({ of, words }) =>
    `${words('accounts.email_provider')}, text messages ${of('accounts.sms_enabled') ? 'on' : 'off'}`,
  tasks: ({ of }) =>
    `${of('turns.max_running_per_user')} running and ${of('turns.max_queued_per_user')} queued turns per user`,
  models: ({ of, fields }) => {
    const own = fields.filter(({ key }) => /^subscription\..+\.enabled$/.test(key));
    return `${own.filter(({ key }) => of(key)).length} of ${own.length} own subscriptions allowed`;
  },
  integrations: ({ of, words }) =>
    [
      of('github_app_id') ? 'GitHub' : '',
      of('gitlab_client_id') ? 'GitLab' : '',
      of('web_search_provider') === 'auto' ? '' : words('web_search_provider'),
    ]
      .filter(Boolean)
      .join(', ') || 'None set up',
  sandboxes: ({ of, words }) => {
    const machines = of('default_execution_profile') !== 'trusted-v1';
    const size = `${words('sandbox_cpu_millicores')}, ${words('sandbox_memory_mib')}`;
    return `${size}, ${machines ? 'virtual machines' : 'containers'}`;
  },
  servers: ({ beside: { servers } }) => (servers === null ? '' : countOf(servers, 'server')),
  'auto-scaling': ({ beside: { autoScaling } }) => {
    if (!autoScaling) return '';
    const { enabled, min_hosts: least, max_hosts: most, provider_id: provider } = autoScaling;
    return enabled ? `${least} to ${most} servers on ${PROVIDERS[provider] ?? provider}` : 'Off';
  },
  security: ({ of, fields }) => {
    const keys = fields.filter(({ path, kind }) => path[1] === 'Keys' && kind === 'secret');
    const unset = keys.filter(({ key }) => !of(key));
    return unset.length ? `${listed(unset.map(({ label }) => label))} not set` : 'All keys set';
  },
  alerts: ({ of }) => (of('alert_webhook_url') ? 'Alerts go to a webhook' : 'No webhook'),
};

/** The settings a summary is written from, which an earlier control plane may not publish. */
const NEEDS: Record<string, string[]> = {
  general: ['site.app_name'],
  'sign-in': ['accounts.signup_enabled', 'accounts.approval_policy'],
  messages: ['accounts.email_provider', 'accounts.sms_enabled'],
  tasks: ['turns.max_running_per_user', 'turns.max_queued_per_user'],
  models: ['subscription.codex.enabled'],
  integrations: ['web_search_provider'],
  sandboxes: ['sandbox_cpu_millicores', 'sandbox_memory_mib', 'default_execution_profile'],
  security: ['control_signing_secret'],
  alerts: ['alert_webhook_url'],
};

/** What is saved in the subject `key`, in a line. Empty where that is not known. */
export function summaryOf(
  key: string,
  { fields }: Catalogue,
  savedOf: ConfigurationState['savedOf'],
  beside: Beside,
): string {
  const fieldOf = (name: string) => fields.find((field) => field.key === name);
  const of = (name: string) => {
    const field = fieldOf(name);
    return field && savedOf(field).value;
  };
  const words = (name: string) => {
    const field = fieldOf(name);
    return field ? valueInWords(field, savedOf(field).value) : '';
  };
  if (NEEDS[key]?.some((name) => !fieldOf(name))) return '';
  return SUMMARIES[key]?.({ of, words, fields, beside }) ?? '';
}
