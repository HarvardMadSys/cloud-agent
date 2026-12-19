'use client';

import { useCallback, useEffect, useState } from 'react';

import {
  getChameleonDefaults,
  saveChameleonDefaults,
  type ChameleonDefaults,
} from '@/lib/api/compute';
import { APIError, getErrorMessage } from '@/lib/utils/errors';

import { parseStringList } from '../hosts/compute-ui';
import { SettingsSection } from '../SettingsSection';
import { sshPublicKeyError } from './CloudLabSettings';

/** Where the section is, for links that open Settings → Compute at it. */
export const CHAMELEON_DEFAULTS_SECTION = 'compute-setting-chameleon';

const RESOURCE_NAME = '[A-Za-z0-9][A-Za-z0-9_.:\\-]{0,127}';

type ResourceKey = 'image' | 'flavor' | 'network' | 'public_network';

const RESOURCES: { key: ResourceKey; label: string; hint: string }[] = [
  { key: 'image', label: 'Image', hint: 'The image each node boots.' },
  { key: 'flavor', label: 'Flavor', hint: 'The bare-metal flavor; baremetal at both sites.' },
  { key: 'network', label: 'Network', hint: 'The network each node joins.' },
  {
    key: 'public_network',
    label: 'Floating IP network',
    hint: 'Where each lease reserves its public address.',
  },
];

const inputClass = 'ui-input min-h-11 w-full';
const hintClass = 'block text-xs text-gray-500 dark:text-gray-400';

/**
 * Settings' defaults for new Chameleon servers and auto-scaling policies. A new
 * server, or a policy when it is saved, takes one for each field it leaves
 * blank; a saved policy then keeps its own values. `maxDuration` is the
 * catalog's bound for a lease, once the catalog has loaded; `onSaved` lets the
 * page read the catalog again, so the forms that start from it see the change.
 */
export default function ChameleonSettings({
  onAccessDenied,
  onSaved,
  maxDuration,
}: {
  onAccessDenied?: (cause: unknown) => void;
  onSaved?: () => void;
  maxDuration?: number;
}) {
  const [saved, setSaved] = useState<ChameleonDefaults | null>(null);
  const [draft, setDraft] = useState<ChameleonDefaults | null>(null);
  const [nodeTypes, setNodeTypes] = useState('');
  const [loading, setLoading] = useState(true);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);

  const fail = useCallback(
    (cause: unknown) => {
      if (cause instanceof APIError && (cause.statusCode === 401 || cause.statusCode === 403)) {
        onAccessDenied?.(cause);
        return;
      }
      setError(getErrorMessage(cause));
    },
    [onAccessDenied],
  );

  const show = useCallback((defaults: ChameleonDefaults) => {
    setSaved(defaults);
    setDraft(defaults);
    setNodeTypes(defaults.node_types.join('\n'));
  }, []);

  const load = useCallback(
    async (signal?: AbortSignal) => {
      setLoading(true);
      try {
        const response = await getChameleonDefaults(signal);
        if (signal?.aborted) return;
        show(response.defaults);
        setError(null);
      } catch (cause) {
        if (!signal?.aborted) fail(cause);
      } finally {
        if (!signal?.aborted) setLoading(false);
      }
    },
    [fail, show],
  );

  useEffect(() => {
    const controller = new AbortController();
    void load(controller.signal);
    return () => controller.abort();
  }, [load]);

  async function submit() {
    if (!draft || busy) return;
    if (
      !Number.isInteger(draft.duration) ||
      draft.duration < 1 ||
      (maxDuration !== undefined && draft.duration > maxDuration)
    ) {
      setError(
        maxDuration === undefined
          ? 'Initial duration must be a whole number of hours, at least 1.'
          : `Initial duration must be a whole number from 1 to ${maxDuration} hours.`,
      );
      return;
    }
    const keyError = sshPublicKeyError(draft.ssh_public_key);
    if (keyError) {
      setError(keyError);
      return;
    }
    setBusy(true);
    setError(null);
    setNotice(null);
    try {
      show((await saveChameleonDefaults(draft)).defaults);
      setNotice(
        'Chameleon defaults saved. New servers and new auto-scaling policies start from them; a saved policy keeps its own values.',
      );
      onSaved?.();
    } catch (cause) {
      fail(cause);
    } finally {
      setBusy(false);
    }
  }

  const changed = draft !== null && JSON.stringify(draft) !== JSON.stringify(saved);

  return (
    <div id={CHAMELEON_DEFAULTS_SECTION} className="mt-10 scroll-mt-6">
      <h2 className="text-lg font-semibold text-gray-900 dark:text-gray-50">Chameleon defaults</h2>
      <p className="mt-1 text-sm text-gray-500 dark:text-gray-400">
        Set up Chameleon once for every new Chameleon server: its node types, image, networks and
        SSH access. Add server uses these and does not ask for them again; only the initial duration
        can change per server. An auto-scaling policy takes these for the fields it leaves blank
        when it is saved, then keeps its own values: change them in the policy.
      </p>
      {error && (
        <div
          role="alert"
          className="mt-6 flex items-center justify-between gap-4 rounded-xl border border-red-200 bg-red-50 px-4 py-3 text-sm text-red-700 dark:border-red-500/25 dark:bg-red-500/10 dark:text-red-400"
        >
          <span>{error}</span>
          {!draft && (
            <button
              type="button"
              className="shrink-0 font-medium underline"
              onClick={() => void load()}
            >
              Retry
            </button>
          )}
        </div>
      )}
      {notice && (
        <p role="status" className="mt-6 text-sm text-gray-600 dark:text-gray-300">
          {notice}
        </p>
      )}
      {loading && !draft && (
        <p role="status" className="mt-8 text-sm text-gray-500 dark:text-gray-400">
          Loading Chameleon defaults…
        </p>
      )}
      {draft && (
        <form
          className="mt-8 space-y-8"
          onSubmit={(event) => {
            event.preventDefault();
            void submit();
          }}
        >
          <fieldset disabled={busy} className="space-y-8">
            <DefaultsFields
              draft={draft}
              nodeTypes={nodeTypes}
              maxDuration={maxDuration}
              onChange={(update) => setDraft((current) => current && { ...current, ...update })}
              onNodeTypes={(value) => {
                setNodeTypes(value);
                setDraft(
                  (current) => current && { ...current, node_types: parseStringList(value) },
                );
              }}
            />
            <div className="flex items-center justify-end">
              <button
                type="submit"
                disabled={!changed || busy}
                className="ui-button ui-button-primary min-h-11 px-5"
              >
                {busy ? 'Saving…' : 'Save defaults'}
              </button>
            </div>
          </fieldset>
        </form>
      )}
    </div>
  );
}

function DefaultsFields({
  draft,
  nodeTypes,
  maxDuration,
  onChange,
  onNodeTypes,
}: {
  draft: ChameleonDefaults;
  nodeTypes: string;
  maxDuration?: number;
  onChange: (update: Partial<ChameleonDefaults>) => void;
  onNodeTypes: (value: string) => void;
}) {
  return (
    <>
      <SettingsSection
        title="Lease"
        description="How long a new lease lasts, and the bare-metal hardware it reserves."
      >
        <section className="ui-card space-y-4 p-5">
          <label className="block max-w-xs space-y-2 text-sm">
            <span className="font-medium">Initial duration (hours)</span>
            <input
              aria-label="Chameleon initial duration (hours)"
              className={inputClass}
              type="number"
              min={1}
              max={maxDuration}
              step={1}
              required
              value={draft.duration}
              onChange={(event) => onChange({ duration: Number(event.target.value) })}
            />
            <span className={hintClass}>
              {maxDuration === undefined ? '' : `A lease lasts at most ${maxDuration} hours. `}
              Chameleon extends a lease only within 48 hours of its end.
            </span>
          </label>
          <label className="block space-y-2 text-sm">
            <span className="font-medium">Preferred node types (top to bottom)</span>
            <textarea
              aria-label="Chameleon preferred node types (top to bottom)"
              className={`${inputClass} font-mono`}
              rows={7}
              spellCheck={false}
              value={nodeTypes}
              onChange={(event) => onNodeTypes(event.target.value)}
            />
            <span className={hintClass}>
              A lease reserves the first type with a node free for its whole length. Put one type
              per line, or separate with commas. Leave blank to take any bare-metal node.
            </span>
          </label>
        </section>
      </SettingsSection>

      <SettingsSection
        title="Image and network"
        description="What each node boots and how it is reached. The defaults suit both bare-metal sites."
      >
        <section className="ui-card grid gap-4 p-5 sm:grid-cols-2">
          {RESOURCES.map(({ key, label, hint }) => (
            <label key={key} className="space-y-2 text-sm">
              <span className="font-medium">{label}</span>
              <input
                aria-label={`Chameleon ${label.toLowerCase()}`}
                className={inputClass}
                maxLength={128}
                pattern={RESOURCE_NAME}
                required
                autoComplete="off"
                value={draft[key]}
                onChange={(event) => onChange({ [key]: event.target.value })}
              />
              <span className={hintClass}>{hint}</span>
            </label>
          ))}
        </section>
      </SettingsSection>

      <SettingsSection
        title="Access"
        description="The user the control plane signs in as, and an extra key for it."
      >
        <section className="ui-card space-y-4 p-5">
          <label className="block max-w-xl space-y-2 text-sm">
            <span className="font-medium">Chameleon SSH user</span>
            <input
              aria-label="Chameleon SSH user"
              className={inputClass}
              maxLength={64}
              pattern="[a-zA-Z_][a-zA-Z0-9_.\-]*"
              required
              autoComplete="off"
              value={draft.ssh_username}
              onChange={(event) => onChange({ ssh_username: event.target.value })}
            />
            <span className={hintClass}>cc on Chameleon&apos;s own images.</span>
          </label>
          <label className="block space-y-2 text-sm">
            <span className="font-medium">SSH public key</span>
            <textarea
              aria-label="Chameleon SSH public key"
              className={`${inputClass} font-mono`}
              rows={3}
              maxLength={8192}
              spellCheck={false}
              autoComplete="off"
              autoCorrect="off"
              placeholder="ssh-ed25519 AAAA..."
              value={draft.ssh_public_key}
              onChange={(event) => onChange({ ssh_public_key: event.target.value })}
            />
            <span className={hintClass}>
              An extra key for this user on new nodes, for example your own. The server&apos;s SSH
              key is always installed.
            </span>
          </label>
        </section>
      </SettingsSection>
    </>
  );
}
