'use client';

import { Switch } from '@/components/ui/Switch';
import { Disclosure } from '@/components/ui/Disclosure';
import Link from 'next/link';
import { McpNoToolsYet, McpProgramTools } from './McpProgramTools';
import { useCallback, useEffect, useId, useRef, useState } from 'react';
import {
  getMcpThreadBindings,
  updateMcpThreadBinding,
  type McpBindingApi,
  type McpBindingRequest,
  type McpCapabilityApi,
  type McpCapabilityKind,
  type McpPolicy,
} from '@/lib/api/mcp';
import { failureText } from '@/lib/utils/errors';
import { ErrorText } from '@/components/ui/ErrorText';
import { SegmentedControl } from '@/components/ui/SegmentedControl';
import { LoadingLine } from '@/components/ui/LoadingLine';
import { Callout } from '@/components/ui/Callout';

/** Agents run without tool approvals. */
const POLICIES: Array<{ value: McpPolicy; label: string }> = [
  { value: 'deny', label: 'Deny' },
  { value: 'allow', label: 'Allow' },
];

const CAPABILITY_GROUPS: Array<{ kind: McpCapabilityKind; label: string }> = [
  { kind: 'tool', label: 'Tools' },
  { kind: 'prompt', label: 'Prompts' },
  { kind: 'resource', label: 'Resources' },
  { kind: 'resource_template', label: 'Resource templates' },
];

interface Selection {
  tools: Record<string, McpPolicy>;
  resources: Record<string, McpPolicy>;
  prompts: Record<string, McpPolicy>;
}

function selectionKey(kind: McpCapabilityKind): keyof Selection {
  if (kind === 'tool') return 'tools';
  if (kind === 'prompt') return 'prompts';
  // A binding has one map per surface: a template is addressed like a resource.
  return 'resources';
}

/** New servers allow every call; existing explicit selections keep their default. */
function defaultPolicy(binding: McpBindingApi): McpPolicy {
  return binding.selection_pending ? 'allow' : 'deny';
}

/** A stored ``confirm`` rule runs without asking, so it reads and saves as Allow. */
function shownPolicy(policy: McpPolicy | undefined): McpPolicy | undefined {
  return policy === 'confirm' ? 'allow' : policy;
}

function toolCount(binding: McpBindingApi): string {
  const count = binding.capabilities.filter((item) => item.kind === 'tool').length;
  return count === 1 ? '1 tool' : `${count} tools`;
}

function selectionOf(binding: McpBindingApi): Selection {
  return { tools: binding.tools, resources: binding.resources, prompts: binding.prompts };
}

/** Policies for every capability currently discovered on a binding. */
function draftSelection(binding: McpBindingApi): Selection {
  const stored = selectionOf(binding);
  const fallback = defaultPolicy(binding);
  const next: Selection = { tools: {}, resources: {}, prompts: {} };
  for (const capability of binding.capabilities) {
    const key = selectionKey(capability.kind);
    next[key][capability.name] = shownPolicy(stored[key][capability.name]) ?? fallback;
  }
  return next;
}

/** The same draft, keyed by connection id, for the panel's editing state. */
function draftSelections(bindings: McpBindingApi[]): Record<number, Selection> {
  return Object.fromEntries(
    bindings.map((binding) => [binding.connection_id, draftSelection(binding)]),
  );
}

/** Keep connection prefixes distinct without renaming any existing unique prefix. */
function nextBindingAlias(preferred: string, connectionId: number, reserved: Set<string>): string {
  const base = /^[A-Za-z0-9][A-Za-z0-9_-]{0,39}$/.test(preferred)
    ? preferred
    : `mcp${connectionId}`;
  let alias = base;
  let counter = 1;
  while (reserved.has(alias)) {
    const suffix = `-${connectionId}${counter > 1 ? `-${counter}` : ''}`;
    alias = base.slice(0, 40 - suffix.length) + suffix;
    counter += 1;
  }
  return alias;
}

/** A stored ambiguous selection is repaired by saving from this panel. */
function uniqueBindingAliases(bindings: McpBindingApi[]): McpBindingApi[] {
  const reserved = new Set(bindings.map((binding) => binding.alias));
  const seen = new Set<string>();
  return bindings.map((binding) => {
    if (!seen.has(binding.alias)) {
      seen.add(binding.alias);
      return binding;
    }
    const alias = nextBindingAlias(binding.alias, binding.connection_id, reserved);
    reserved.add(alias);
    return { ...binding, alias };
  });
}

function PolicyControl({
  name,
  value,
  onChange,
}: {
  name: string;
  value: McpPolicy;
  onChange: (policy: McpPolicy) => void;
}) {
  return (
    <SegmentedControl
      kind="radio"
      size="sm"
      name={useId()}
      label={`Policy for ${name}`}
      items={POLICIES}
      value={value}
      onChange={onChange}
      className="shrink-0"
    />
  );
}

function CapabilityList({
  capabilities,
  selection,
  onPolicy,
}: {
  capabilities: McpCapabilityApi[];
  selection: Selection;
  onPolicy: (kind: McpCapabilityKind, name: string, policy: McpPolicy) => void;
}) {
  return (
    <>
      {CAPABILITY_GROUPS.map((group) => {
        const items = capabilities.filter((capability) => capability.kind === group.kind);
        if (items.length === 0) return null;
        const key = selectionKey(group.kind);
        return (
          <div key={group.kind} className="mt-3">
            <h4 className="text-[12px] font-semibold uppercase tracking-[0.08em] text-secondary">
              {group.label}
            </h4>
            {items.map((capability) => (
              <div
                key={capability.name}
                className="mt-2 flex flex-col gap-2 border-t border-gray-100 dark:border-white/5 pt-2 first:border-t-0 sm:flex-row sm:items-center sm:justify-between"
              >
                <div className="min-w-0">
                  <p className="truncate font-mono text-xs text-gray-800 dark:text-gray-200">
                    {capability.name}
                  </p>
                  {capability.description ? (
                    <p className="mt-0.5 text-xs text-secondary">{capability.description}</p>
                  ) : null}
                </div>
                <PolicyControl
                  name={capability.name}
                  value={selection[key][capability.name] ?? 'deny'}
                  onChange={(policy) => onPolicy(capability.kind, capability.name, policy)}
                />
              </div>
            ))}
          </div>
        );
      })}
    </>
  );
}

/** Connected servers are available automatically; this panel manages overrides. */
interface McpSessionPanelProps {
  threadId: string;
}

export function McpSessionPanel(props: McpSessionPanelProps) {
  // Reset drafts before another conversation renders.
  return <McpSessionPanelContent key={props.threadId} {...props} />;
}

function McpSessionPanelContent({ threadId }: McpSessionPanelProps) {
  const [bindings, setBindings] = useState<McpBindingApi[]>([]);
  const [selections, setSelections] = useState<Record<number, Selection>>({});
  const [loading, setLoading] = useState(false);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [loaded, setLoaded] = useState(false);
  const selectionOperation = useRef(false);
  const load = useCallback(async () => {
    if (selectionOperation.current) return;
    selectionOperation.current = true;
    setLoading(true);
    setError(null);
    try {
      const bindingResponse = await getMcpThreadBindings(threadId);
      const uniqueBindings = uniqueBindingAliases(bindingResponse.bindings);
      setBindings(uniqueBindings);
      setSelections(draftSelections(uniqueBindings));
      if (
        uniqueBindings.some(
          (binding, index) => binding.alias !== bindingResponse.bindings[index].alias,
        )
      ) {
        setNotice(
          'Duplicate connection aliases were adjusted. Save permissions to apply these names.',
        );
      }
      setLoaded(true);
    } catch (cause: unknown) {
      setError(failureText(cause, 'Could not load MCP settings.'));
    } finally {
      selectionOperation.current = false;
      setLoading(false);
    }
  }, [threadId]);

  useEffect(() => {
    void load();
  }, [load]);

  function setPolicy(
    connectionId: number,
    kind: McpCapabilityKind,
    name: string,
    policy: McpPolicy,
  ) {
    if (selectionOperation.current) return;
    setSelections((current) => {
      const selection = current[connectionId];
      if (!selection) return current;
      const key = selectionKey(kind);
      const next: Selection = {
        ...selection,
        [key]: { ...selection[key], [name]: policy },
      };
      return { ...current, [connectionId]: next };
    });
  }

  async function persist(binding: McpBindingApi, message: string) {
    if (selectionOperation.current) return;
    selectionOperation.current = true;
    setSaving(true);
    setError(null);
    setNotice(null);
    try {
      const payload: McpBindingRequest = {
        connection_id: binding.connection_id,
        alias: binding.alias,
        enabled: binding.enabled,
        use_defaults: binding.selection_pending,
        tools: binding.tools,
        resources: binding.resources,
        prompts: binding.prompts,
      };
      const response = await updateMcpThreadBinding(threadId, payload);
      setBindings(response.bindings);
      // Keep unsaved edits to every other server.
      const saved = response.bindings.find((item) => item.connection_id === binding.connection_id);
      setSelections((drafts) => ({
        ...draftSelections(response.bindings),
        ...drafts,
        ...(saved ? { [saved.connection_id]: draftSelection(saved) } : {}),
      }));
      setNotice(message);
    } catch (cause: unknown) {
      setError(failureText(cause, 'Could not save server settings.'));
    } finally {
      selectionOperation.current = false;
      setSaving(false);
    }
  }

  function toggle(binding: McpBindingApi) {
    const enabled = !binding.enabled;
    const hasAllowedTools = Object.values(selectionOf(binding)).some((rules) =>
      Object.values(rules).some((policy) => policy !== 'deny'),
    );
    // A previously empty selection becomes the standard allow-every-call mode; custom permissions
    // survive switching a server off and on.
    const next =
      enabled && !hasAllowedTools && !binding.selection_pending
        ? { ...binding, enabled, selection_pending: true, tools: {}, resources: {}, prompts: {} }
        : { ...binding, enabled };
    void persist(
      next,
      enabled
        ? `${binding.connection_label} will be available with your next message.`
        : `${binding.connection_label} is off for this conversation.`,
    );
  }

  function savePermissions(binding: McpBindingApi, reset = false) {
    const selection = selections[binding.connection_id] ?? draftSelection(binding);
    const next = reset
      ? { ...binding, selection_pending: true, tools: {}, resources: {}, prompts: {} }
      : { ...binding, ...selection };
    void persist(
      next,
      reset
        ? 'Permissions reset. Every tool is allowed.'
        : 'Permissions saved. Restrictions apply immediately; newly available tools appear with your next message.',
    );
  }

  return (
    <div>
      <fieldset
        aria-labelledby="mcp-selection"
        className="mt-6 min-w-0"
        disabled={loading || saving}
      >
        <div className="flex items-center justify-between gap-3">
          <h3 id="mcp-selection" className="text-sm font-semibold text-gray-900 dark:text-gray-100">
            MCP servers
          </h3>
          <div className="flex gap-3 text-xs text-secondary">
            <Link href="/settings/plugins" className="hover:underline">
              Manage servers
            </Link>
            <button
              type="button"
              onClick={() => void load()}
              disabled={loading}
              className="hover:underline disabled:opacity-60"
            >
              {loading ? 'Refreshing…' : 'Refresh'}
            </button>
          </div>
        </div>
        <p className="mt-2 text-xs leading-5 text-secondary">
          Connected servers are available automatically. Your agent calls their tools without
          asking, unless you deny a tool below.
        </p>
        {notice ? (
          <p role="status" className="mt-3 text-sm text-status-success">
            {notice}
          </p>
        ) : null}
        {error ? (
          <ErrorText role="alert" className="mt-3 text-sm">
            {error}
          </ErrorText>
        ) : null}
        {loading && !loaded ? (
          <LoadingLine className="mt-3 text-sm">Loading servers…</LoadingLine>
        ) : null}
        {loaded && bindings.length === 0 ? (
          <div className="mt-4 rounded-xl border border-dashed border-gray-200 p-5 text-center dark:border-white/10">
            <p className="text-sm text-gray-600 dark:text-gray-400">
              Connect a server to give your agent access to your tools and data.
            </p>
            <Link
              href="/settings/plugins"
              className="mt-3 inline-block text-sm font-medium text-gray-900 underline dark:text-gray-100"
            >
              Add MCP server
            </Link>
          </div>
        ) : null}
        {bindings.map((binding) => {
          const selection = selections[binding.connection_id] ?? draftSelection(binding);
          return (
            <div
              key={binding.connection_id}
              className="mt-3 rounded-xl border border-gray-200 p-3 dark:border-white/10"
            >
              <div className="flex items-center justify-between gap-3">
                <div className="min-w-0">
                  <p className="font-medium text-gray-900 dark:text-gray-50">
                    {binding.connection_label}
                  </p>
                  <p className="mt-0.5 text-xs text-secondary">
                    {!binding.enabled
                      ? 'Off for this task'
                      : !binding.available
                        ? 'Needs attention'
                        : `${toolCount(binding)} · Enabled`}
                  </p>
                </div>
                <Switch
                  aria-label={`Use ${binding.connection_label} in this task`}
                  checked={binding.enabled}
                  onChange={() => toggle(binding)}
                />
              </div>
              {!binding.available ? (
                <Callout as="p" className="mt-2 text-xs leading-5">
                  {binding.error ?? 'This server is currently unavailable.'}{' '}
                  <Link href="/settings/plugins" className="underline">
                    Manage connection
                  </Link>
                </Callout>
              ) : null}
              {binding.capabilities.length && binding.location === 'sandbox' ? (
                <McpProgramTools capabilities={binding.capabilities} />
              ) : binding.capabilities.length ? (
                <Disclosure
                  className="mt-3"
                  summary="Tools and permissions"
                  summaryClassName="text-xs text-secondary"
                >
                  <CapabilityList
                    capabilities={binding.capabilities}
                    selection={selection}
                    onPolicy={(kind, name, policy) =>
                      setPolicy(binding.connection_id, kind, name, policy)
                    }
                  />
                  <div className="mt-3 flex flex-wrap gap-3">
                    <button
                      type="button"
                      onClick={() => savePermissions(binding)}
                      className="ui-button ui-button-primary text-[13px]"
                    >
                      Save permissions
                    </button>
                    <button
                      type="button"
                      onClick={() => savePermissions(binding, true)}
                      className="text-xs text-secondary hover:underline"
                    >
                      Reset to allow every tool
                    </button>
                  </div>
                </Disclosure>
              ) : binding.available ? (
                <McpNoToolsYet program={binding.location === 'sandbox'} />
              ) : null}
            </div>
          );
        })}
      </fieldset>
    </div>
  );
}
