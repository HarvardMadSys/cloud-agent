'use client';

import { useCallback, useEffect, useRef, useState } from 'react';

import { useAuth } from '@/components/providers';
import { hasAgentPermission } from '@/components/providers/AuthProvider';
import {
  getCloudLabDefaults,
  saveCloudLabDefaults,
  type CloudLabDefaults,
} from '@/lib/api/compute';
import { getErrorMessage } from '@/lib/utils/errors';

import { providerSettingsSection } from '../hosts/ComputeCredentials';
import { parseStringList } from '../hosts/compute-ui';
import { SettingsSection } from '../SettingsSection';
import { accessDenied, RetryAlert } from '../shared';
import type { ReviewOutcome } from './ReviewChangesDialog';
import { CardHeading, OpenReview, ReviewFooter, useReview } from './ReviewedEditing';
import { changedRows, type ReviewField } from './reviewRows';

/** The defaults in the order the card shows them, as the review names them. */
const FIELDS: ReviewField<CloudLabDefaults>[] = [
  { key: 'project', label: 'CloudLab project' },
  { key: 'duration', label: 'Initial duration (hours)' },
  { key: 'node_types', label: 'Preferred node types (top to bottom)' },
  { key: 'profile_project', label: 'Template project' },
  { key: 'profile_name', label: 'Template name' },
  { key: 'node_type_binding', label: 'Node type profile parameter' },
  { key: 'ssh_username', label: 'CloudLab SSH user' },
];

function AccessDenied() {
  return (
    <div className="flex flex-1 flex-col items-center justify-center gap-3 p-8">
      <h1 className="text-xl font-semibold text-gray-900 dark:text-gray-50">
        Admin access required
      </h1>
      <p className="text-sm text-gray-500 dark:text-gray-400">
        CloudLab settings are visible to admins only.
      </p>
    </div>
  );
}

interface CloudLabSettingsProps {
  onAccessDenied?: (cause: unknown) => void;
  /** After a save, so forms that start from these defaults can read them again. */
  onSaved?: () => void;
}

export default function CloudLabSettings({ onAccessDenied, onSaved }: CloudLabSettingsProps) {
  const { state } = useAuth();
  if (!hasAgentPermission(state.user?.agent_access, 'agent.admin')) {
    return <AccessDenied />;
  }
  return (
    <CloudLabSettingsForm
      key={state.user?.id ?? 'admin'}
      onAccessDenied={onAccessDenied}
      onSaved={onSaved}
    />
  );
}

function CloudLabSettingsForm({ onAccessDenied, onSaved }: CloudLabSettingsProps) {
  const [saved, setSaved] = useState<CloudLabDefaults | null>(null);
  const [draft, setDraft] = useState<CloudLabDefaults | null>(null);
  const [nodeTypes, setNodeTypes] = useState('');
  const [loading, setLoading] = useState(true);
  const [busy, setBusy] = useState(false);
  const [denied, setDenied] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [editing, setEditing] = useState(false);
  const editButton = useRef<HTMLButtonElement>(null);
  const review = useReview<CloudLabDefaults>();

  const fail = useCallback(
    (cause: unknown) => {
      if (accessDenied(cause)) {
        setDenied(true);
        setSaved(null);
        setDraft(null);
        setError(null);
        setNotice(null);
        onAccessDenied?.(cause);
        return;
      }
      setError(getErrorMessage(cause));
    },
    [onAccessDenied],
  );

  const load = useCallback(
    async (signal?: AbortSignal) => {
      setLoading(true);
      try {
        const response = await getCloudLabDefaults(signal);
        if (signal?.aborted) return;
        setSaved(response.defaults);
        setDraft(response.defaults);
        setNodeTypes(response.defaults.node_types.join('\n'));
        setEditing(false);
        setError(null);
      } catch (cause) {
        if (!signal?.aborted) fail(cause);
      } finally {
        if (!signal?.aborted) setLoading(false);
      }
    },
    [fail],
  );

  useEffect(() => {
    const controller = new AbortController();
    void load(controller.signal);
    return () => controller.abort();
  }, [load]);

  function updateDraft(update: Partial<CloudLabDefaults>) {
    setDraft((current) => (current ? { ...current, ...update } : current));
  }

  function show(defaults: CloudLabDefaults) {
    setSaved(defaults);
    setDraft(defaults);
    setNodeTypes(defaults.node_types.join('\n'));
  }

  function cancel() {
    if (saved) show(saved);
    setError(null);
    setEditing(false);
    requestAnimationFrame(() => editButton.current?.focus());
  }

  /** Checks the draft, then opens its review. */
  function prepare() {
    if (!draft || !saved || busy) return;
    if (!Number.isInteger(draft.duration) || draft.duration < 1 || draft.duration > 168) {
      setError('Initial duration must be a whole number from 1 to 168 hours.');
      return;
    }
    setError(null);
    review.open(changedRows(FIELDS, saved, draft), draft);
  }

  async function save(defaults: CloudLabDefaults): Promise<ReviewOutcome> {
    setBusy(true);
    setError(null);
    setNotice(null);
    try {
      show((await saveCloudLabDefaults(defaults)).defaults);
      setNotice('CloudLab defaults saved. New allocations use the preferred order immediately.');
      onSaved?.();
      return { saved: true };
    } catch (cause) {
      fail(cause);
      return accessDenied(cause)
        ? { saved: false }
        : { saved: false, refusal: getErrorMessage(cause) };
    } finally {
      setBusy(false);
    }
  }

  if (denied) return <AccessDenied />;

  const changes = draft && saved ? changedRows(FIELDS, saved, draft) : [];
  const inputClass = 'ui-input min-h-11 w-full';

  return (
    <>
      <div id={providerSettingsSection('cloudlab')} className="mt-6 scroll-mt-6">
        <CardHeading
          editing={editing}
          canEdit={draft !== null}
          busy={busy}
          editLabel="Edit CloudLab defaults"
          editButton={editButton}
          onEdit={() => {
            setEditing(true);
            requestAnimationFrame(() =>
              document.getElementById('cloudlab-setting-project')?.focus(),
            );
          }}
        >
          <h2 className="text-lg font-semibold text-gray-900 dark:text-gray-50">
            CloudLab defaults
          </h2>
        </CardHeading>
        <p className="mt-1 text-sm text-gray-500 dark:text-gray-400">
          Set up CloudLab once for every new CloudLab server: its project, template, node types and
          SSH user. Add server uses these and does not ask for them again; only the initial duration
          can change per server.
        </p>
      </div>
      {error && <RetryAlert onRetry={draft ? undefined : () => void load()}>{error}</RetryAlert>}
      {notice && (
        <p role="status" className="mt-6 text-sm text-gray-600 dark:text-gray-300">
          {notice}
        </p>
      )}
      {loading && (
        <p role="status" className="mt-8 text-sm text-gray-500 dark:text-gray-400">
          Loading CloudLab settings…
        </p>
      )}
      {draft && (
        <form
          className="mt-8 space-y-8"
          onSubmit={(event) => {
            event.preventDefault();
            prepare();
          }}
        >
          {/* Read-only until Edit: the fields show the saved defaults. */}
          <fieldset
            disabled={busy || !editing}
            className={`space-y-8 ${editing ? '' : 'ui-settings-view'}`}
          >
            <SettingsSection
              title="Allocation defaults"
              description="Choose the project, initial lifetime, and preferred hardware for new CloudLab servers."
            >
              <section className="ui-card space-y-4 p-5">
                <div className="grid gap-4 sm:grid-cols-2">
                  <label className="space-y-2 text-sm">
                    <span className="font-medium">CloudLab project</span>
                    <input
                      id="cloudlab-setting-project"
                      aria-label="CloudLab project"
                      className={inputClass}
                      maxLength={128}
                      value={draft.project}
                      onChange={(event) => updateDraft({ project: event.target.value })}
                    />
                    <span className="block text-xs text-gray-500 dark:text-gray-400">
                      Project that will own new experiments.
                    </span>
                  </label>
                  <label className="space-y-2 text-sm">
                    <span className="font-medium">Initial duration (hours)</span>
                    <input
                      id="cloudlab-setting-duration"
                      aria-label="Initial duration (hours)"
                      className={inputClass}
                      type="number"
                      min={1}
                      max={168}
                      step={1}
                      required
                      value={draft.duration}
                      onChange={(event) => updateDraft({ duration: Number(event.target.value) })}
                    />
                  </label>
                </div>
                <label className="block space-y-2 text-sm">
                  <span className="font-medium">Preferred node types (top to bottom)</span>
                  <textarea
                    aria-label="Preferred node types (top to bottom)"
                    className={`${inputClass} font-mono`}
                    rows={6}
                    spellCheck={false}
                    value={nodeTypes}
                    onChange={(event) => {
                      setNodeTypes(event.target.value);
                      updateDraft({ node_types: parseStringList(event.target.value) });
                    }}
                  />
                  <span className="block text-xs text-gray-500 dark:text-gray-400">
                    New allocations try each type from top to bottom. Put one type per line, or
                    separate with commas. The curated defaults favor newer general-purpose types
                    with more than 20 nodes in total. Leave blank to use the profile&apos;s
                    hardware.
                  </span>
                </label>
              </section>
            </SettingsSection>

            <SettingsSection
              title="Machine template and access"
              description="Customize the machine template, and the user new servers are signed in as with the SSH key in Settings → Compute."
            >
              <section className="ui-card space-y-4 p-5">
                <div className="grid gap-4 sm:grid-cols-2">
                  <label className="space-y-2 text-sm">
                    <span className="font-medium">Template project</span>
                    <input
                      id="cloudlab-setting-profile_project"
                      aria-label="Template project"
                      className={inputClass}
                      maxLength={128}
                      value={draft.profile_project}
                      onChange={(event) => updateDraft({ profile_project: event.target.value })}
                    />
                    <span className="block text-xs text-gray-500 dark:text-gray-400">
                      Project that publishes the CloudLab profile.
                    </span>
                  </label>
                  <label className="space-y-2 text-sm">
                    <span className="font-medium">Template name</span>
                    <input
                      id="cloudlab-setting-profile_name"
                      aria-label="Template name"
                      className={inputClass}
                      maxLength={128}
                      value={draft.profile_name}
                      onChange={(event) => updateDraft({ profile_name: event.target.value })}
                    />
                    <span className="block text-xs text-gray-500 dark:text-gray-400">
                      Name of the CloudLab profile to use.
                    </span>
                  </label>
                </div>
                <label className="block max-w-xl space-y-2 text-sm">
                  <span className="font-medium">Node type profile parameter</span>
                  <input
                    aria-label="Node type profile parameter"
                    className={inputClass}
                    maxLength={64}
                    pattern="[A-Za-z][A-Za-z0-9_]{0,63}"
                    required
                    value={draft.node_type_binding}
                    onChange={(event) => updateDraft({ node_type_binding: event.target.value })}
                  />
                  <span className="block text-xs text-gray-500 dark:text-gray-400">
                    Profile parameter used to select hardware, usually phystype. An explicit value
                    in an allocation&apos;s profile parameters pins that type.
                  </span>
                </label>
                <label className="block max-w-xl space-y-2 text-sm">
                  <span className="font-medium">CloudLab SSH user</span>
                  <input
                    id="cloudlab-setting-ssh_username"
                    aria-label="CloudLab SSH user"
                    className={inputClass}
                    maxLength={64}
                    autoComplete="off"
                    value={draft.ssh_username}
                    onChange={(event) => updateDraft({ ssh_username: event.target.value })}
                  />
                </label>
              </section>
            </SettingsSection>
          </fieldset>
          {editing && (
            <ReviewFooter
              subject="CloudLab defaults"
              changed={changes.length}
              busy={busy}
              onCancel={cancel}
              onReview={(button) => {
                review.returnFocus.current = button;
              }}
              className="border-t border-border pt-4"
            />
          )}
        </form>
      )}
      <OpenReview
        review={review}
        busy={busy}
        description="New CloudLab servers start from these defaults. Servers already added keep theirs. Check the values before applying."
        save={save}
        onSaved={() => setEditing(false)}
        focusAfter={editButton}
      />
    </>
  );
}
