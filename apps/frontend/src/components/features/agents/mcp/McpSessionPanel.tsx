'use client';

import { About } from '@/components/ui/About';
import { Switch } from '@/components/ui/Switch';
import { Disclosure } from '@/components/ui/Disclosure';
import { EmptyState } from '@/components/ui/EmptyState';
import Link from 'next/link';
import { McpNoToolsYet, McpProgramTools } from './McpProgramTools';
import { useCallback, useEffect, useId, useState } from 'react';
import { useT } from '@/components/providers';
import {
  getMcpThreadBindings,
  updateMcpThreadBinding,
  type McpBindingApi,
  type McpCapabilityApi,
  type McpCapabilityKind,
  type McpPolicy,
} from '@/lib/api/mcp';
import { bindingRequest, switched, unlistedDenials } from './bindingChanges';
import { useAction } from '@/lib/useAction';
import {
  failure,
  say,
  type Message,
  type TranslationKey,
  type Translator,
} from '@/lib/i18n/translate';
import { ErrorText } from '@/components/ui/ErrorText';
import { SegmentedControl } from '@/components/ui/SegmentedControl';
import { LoadingLine } from '@/components/ui/LoadingLine';
import { Callout } from '@/components/ui/Callout';
import '@/lib/i18n/dictionaries/mcpSession';

/** Agents run without tool approvals. */
const POLICIES = ['deny', 'allow'] as const;

const CAPABILITY_GROUPS: Array<{ kind: McpCapabilityKind; label: TranslationKey }> = [
  { kind: 'tool', label: 'attach.tools' },
  { kind: 'prompt', label: 'mcpSession.prompts' },
  { kind: 'resource', label: 'mcpSession.resources' },
  { kind: 'resource_template', label: 'mcpSession.resourceTemplates' },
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

function enabledTools(t: Translator, binding: McpBindingApi): string {
  const count = binding.capabilities.filter((item) => item.kind === 'tool').length;
  return t(count === 1 ? 'mcpSession.enabled.one' : 'mcpSession.enabled.other', { count });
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
  held,
  onChange,
}: {
  name: string;
  value: McpPolicy;
  held: boolean;
  onChange: (policy: McpPolicy) => void;
}) {
  const t = useT();
  return (
    <SegmentedControl
      kind="radio"
      size="sm"
      name={useId()}
      label={t('mcpSession.policy', { name })}
      items={POLICIES.map((policy) => ({
        value: policy,
        label: t(`mcpSession.policy.${policy}`),
      }))}
      value={value}
      held={held}
      onChange={onChange}
      className="shrink-0"
    />
  );
}

function CapabilityList({
  capabilities,
  selection,
  held,
  onPolicy,
}: {
  capabilities: McpCapabilityApi[];
  selection: Selection;
  held: boolean;
  onPolicy: (kind: McpCapabilityKind, name: string, policy: McpPolicy) => void;
}) {
  const t = useT();
  return (
    <>
      {CAPABILITY_GROUPS.map((group) => {
        const items = capabilities.filter((capability) => capability.kind === group.kind);
        if (items.length === 0) return null;
        const key = selectionKey(group.kind);
        return (
          <div key={group.kind} className="mt-3">
            <h4 className="text-[12px] font-semibold uppercase tracking-[0.08em] text-secondary">
              {t(group.label)}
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
                  held={held}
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
  const t = useT();
  const [bindings, setBindings] = useState<McpBindingApi[]>([]);
  const [selections, setSelections] = useState<Record<number, Selection>>({});
  // A read and a save take turns, and no permission changes under either.
  const { busy, error, run } = useAction<'load' | 'save'>((cause, key) =>
    say(t, failure(cause, key === 'load' ? 'mcpSession.loadFailed' : 'mcpSession.saveFailed')),
  );
  const loading = busy === 'load';
  const [notice, setNotice] = useState<Message | null>(null);
  const [loaded, setLoaded] = useState(false);
  const load = useCallback(async () => {
    const bindingResponse = await getMcpThreadBindings(threadId);
    const uniqueBindings = uniqueBindingAliases(bindingResponse.bindings);
    setBindings(uniqueBindings);
    setSelections(draftSelections(uniqueBindings));
    if (
      uniqueBindings.some(
        (binding, index) => binding.alias !== bindingResponse.bindings[index].alias,
      )
    ) {
      setNotice({ key: 'mcpSession.aliases' });
    }
    setLoaded(true);
  }, [threadId]);

  useEffect(() => {
    void run(load, 'load');
  }, [run, load]);

  function setPolicy(
    connectionId: number,
    kind: McpCapabilityKind,
    name: string,
    policy: McpPolicy,
  ) {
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

  async function persist(binding: McpBindingApi, message: Message) {
    setNotice(null);
    const response = await updateMcpThreadBinding(threadId, bindingRequest(binding));
    setBindings(response.bindings);
    // Keep unsaved edits to every other server.
    const saved = response.bindings.find((item) => item.connection_id === binding.connection_id);
    setSelections((drafts) => ({
      ...draftSelections(response.bindings),
      ...drafts,
      ...(saved ? { [saved.connection_id]: draftSelection(saved) } : {}),
    }));
    setNotice(message);
  }

  function toggle(binding: McpBindingApi) {
    const enabled = !binding.enabled;
    const message: Message = {
      key: enabled ? 'mcpSession.turnedOn' : 'mcpSession.turnedOff',
      vars: { name: binding.connection_label },
    };
    void run(() => persist(switched(binding, enabled), message), 'save');
  }

  function savePermissions(binding: McpBindingApi, reset = false) {
    const selection = selections[binding.connection_id] ?? draftSelection(binding);
    const kept = (key: keyof Selection) => ({
      ...unlistedDenials(binding[key], selection[key]),
      ...selection[key],
    });
    const withStoredDenials: Selection = {
      tools: kept('tools'),
      resources: kept('resources'),
      prompts: kept('prompts'),
    };
    const next = reset
      ? { ...binding, selection_pending: true, tools: {}, resources: {}, prompts: {} }
      : { ...binding, ...withStoredDenials };
    const message: Message = { key: reset ? 'mcpSession.wasReset' : 'mcpSession.saved' };
    void run(() => persist(next, message), 'save');
  }

  return (
    <div>
      <div className="mt-6 flex items-center justify-between gap-3">
        <div className="flex items-center gap-1">
          <h3 id="mcp-selection" className="text-sm font-semibold text-gray-900 dark:text-gray-100">
            {t('attach.mcp')}
          </h3>
          <About name={t('attach.mcp')}>{t('mcpSession.about')}</About>
        </div>
        <div className="flex gap-3 text-xs text-secondary">
          <Link href="/settings/plugins" className="hover:underline">
            {t('mcpSession.manage')}
          </Link>
          <button
            type="button"
            onClick={() => void run(load, 'load')}
            aria-disabled={busy !== false}
            className="ui-button-held hover:underline"
          >
            {t(loading ? 'mcpSession.refreshing' : 'mcpSession.refresh')}
          </button>
        </div>
      </div>
      <fieldset aria-labelledby="mcp-selection" className="min-w-0" aria-busy={busy !== false}>
        {notice ? (
          <p role="status" className="mt-3 text-sm text-status-success">
            {say(t, notice)}
          </p>
        ) : null}
        {error ? (
          <ErrorText role="alert" className="mt-3 text-sm">
            {error}
          </ErrorText>
        ) : null}
        {loading && !loaded ? (
          <LoadingLine className="mt-3 text-sm">{t('mcpSession.loading')}</LoadingLine>
        ) : null}
        {loaded && bindings.length === 0 ? (
          <EmptyState as="div" boxed className="mt-4 text-sm">
            <p>{t('mcpSession.empty')}</p>
            <Link href="/settings/plugins" className="ui-link mt-3 inline-block font-medium">
              {t('attach.mcpAdd')}
            </Link>
          </EmptyState>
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
                      ? t('mcpSession.off')
                      : !binding.available
                        ? t('mcpSession.attention')
                        : enabledTools(t, binding)}
                  </p>
                </div>
                <Switch
                  aria-label={t('mcpSession.use', { name: binding.connection_label })}
                  checked={binding.enabled}
                  busy={busy !== false}
                  onChange={() => toggle(binding)}
                />
              </div>
              {!binding.available ? (
                <Callout as="p" className="mt-2 text-xs leading-5">
                  {binding.error ?? t('mcpSession.unavailable')}{' '}
                  <Link href="/settings/plugins" className="underline">
                    {t('attach.mcpManage')}
                  </Link>
                </Callout>
              ) : null}
              {binding.capabilities.length && binding.location === 'sandbox' ? (
                <McpProgramTools capabilities={binding.capabilities} />
              ) : binding.capabilities.length ? (
                <Disclosure
                  className="mt-3"
                  summary={t('mcpSession.permissions')}
                  summaryClassName="text-xs text-secondary"
                >
                  <CapabilityList
                    capabilities={binding.capabilities}
                    selection={selection}
                    held={busy !== false}
                    onPolicy={(kind, name, policy) =>
                      setPolicy(binding.connection_id, kind, name, policy)
                    }
                  />
                  <div className="mt-3 flex flex-wrap gap-3">
                    <button
                      type="button"
                      aria-disabled={busy !== false}
                      aria-busy={busy === 'save'}
                      onClick={() => savePermissions(binding)}
                      className="ui-button ui-button-primary ui-button-held text-[13px]"
                    >
                      {t('mcpSession.save')}
                    </button>
                    <button
                      type="button"
                      aria-disabled={busy !== false}
                      onClick={() => savePermissions(binding, true)}
                      className="ui-button-held text-xs text-secondary hover:underline"
                    >
                      {t('mcpSession.reset')}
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
