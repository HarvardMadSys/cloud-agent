import { useCallback, useEffect, useRef, useState } from 'react';

import { FormField } from '@/components/ui/FormField';
import {
  getCloudLabPreferredNodes,
  type CloudLabAutoscalingConfiguration,
  type CloudLabPreferredNodesSnapshot,
  type ComputeCatalog,
} from '@/lib/api/compute';
import { getErrorMessage } from '@/lib/utils/errors';
import { usePoll } from '@/lib/usePoll';
import { LoadingLine } from '@/components/ui/LoadingLine';
import { EmptyState } from '@/components/ui/EmptyState';
import { Section } from '@/components/ui/Section';

import { fieldDefault, NodeTypesField, NumericField, RegisteredHostKeys } from './autoscaling-ui';
import { Time } from '../shared';
import { HeadingAbout } from '../console';
import { useFieldsLocked } from '../settings/fieldsLocked';
import { SUBGROUP_LABEL } from '../settings/settingRows';
import { buttonClass, FORM_ROW, inputClass, TEXT_LINK } from './compute-ui';

export function parseBindings(value: string): Record<string, unknown> {
  const parsed = JSON.parse(value) as unknown;
  if (!parsed || Array.isArray(parsed) || typeof parsed !== 'object') {
    throw new Error('Profile parameters must be a JSON object.');
  }
  return parsed as Record<string, unknown>;
}

export function bindingsHaveValues(value: string): boolean {
  try {
    return Object.keys(parseBindings(value)).length > 0;
  } catch {
    return value.trim().length > 0;
  }
}

function selectedNodeType(value: string, binding: string): string | null {
  try {
    const selected = parseBindings(value)[binding];
    return typeof selected === 'string' ? selected : null;
  } catch {
    return null;
  }
}

/** Live counts of CloudLab's preferred node types, refreshed every minute. */
function usePreferredNodes() {
  const [availability, setAvailability] = useState<CloudLabPreferredNodesSnapshot | null>(null);
  const [availabilityLoading, setAvailabilityLoading] = useState(true);
  const [availabilityError, setAvailabilityError] = useState<string | null>(null);
  const mounted = useRef(true);
  const availabilityGeneration = useRef(0);

  const loadAvailability = useCallback(async (signal?: AbortSignal) => {
    const generation = ++availabilityGeneration.current;
    try {
      const next = await getCloudLabPreferredNodes(signal);
      if (!mounted.current || generation !== availabilityGeneration.current) return;
      setAvailability(next);
      setAvailabilityError(null);
    } catch (nextError) {
      if (
        !mounted.current ||
        generation !== availabilityGeneration.current ||
        (nextError instanceof DOMException && nextError.name === 'AbortError')
      )
        return;
      setAvailability(null);
      setAvailabilityError(getErrorMessage(nextError));
    } finally {
      if (mounted.current && generation === availabilityGeneration.current) {
        setAvailabilityLoading(false);
      }
    }
  }, []);

  useEffect(() => {
    mounted.current = true;
    const controller = new AbortController();
    void loadAvailability(controller.signal);
    return () => {
      mounted.current = false;
      controller.abort();
    };
  }, [loadAvailability]);
  usePoll(loadAvailability, 60_000);

  return { availability, availabilityLoading, availabilityError };
}

/** CloudLab's public inventory of the preferred node types; Use pins one for the pool. */
function PreferredNodeInventory({
  selectedType,
  onChoose,
}: {
  selectedType: string | null;
  onChoose: (nodeType: string) => void;
}) {
  const { availability, availabilityLoading, availabilityError } = usePreferredNodes();
  const locked = useFieldsLocked();
  return (
    <section className={`${FORM_ROW} space-y-2`} aria-label="Preferred CloudLab node types">
      <div className="flex flex-wrap items-start justify-between gap-2">
        <HeadingAbout
          name="Preferred node inventory"
          about="Newer general-purpose types with more than 20 nodes in total, at least 16 physical cores and 128 GiB of RAM. A type stays listed while none is free."
        >
          <h4 className={SUBGROUP_LABEL}>Preferred node inventory</h4>
        </HeadingAbout>
        {availability && (
          <span className="text-xs text-muted">
            Observed <Time value={availability.observed_at} fallback="Not observed" />
          </span>
        )}
      </div>
      {availabilityLoading && !availability && (
        <LoadingLine>Loading preferred-node availability…</LoadingLine>
      )}
      {availabilityError && (
        <p role="status" className="text-sm text-status-warning">
          Preferred-node availability is temporarily unavailable. Existing settings are unaffected.
        </p>
      )}
      {availability && availability.nodes.length === 0 && (
        <EmptyState>No node types currently pass the preferred-node filters.</EmptyState>
      )}
      {availability && availability.nodes.length > 0 && (
        <ul className="divide-y divide-border/60" aria-label="Preferred node availability">
          {availability.nodes.map((node) => (
            <li
              key={`${node.site}:${node.node_type}`}
              className="flex flex-wrap items-center justify-between gap-3 py-3 first:pt-0 last:pb-0"
            >
              <div>
                <p className="text-sm font-medium text-foreground">
                  {node.node_type} · {node.available} free of {node.total}
                </p>
                <p className="text-xs text-secondary">
                  {node.site} · {node.physical_cores} cores / {node.logical_threads} threads ·{' '}
                  {node.memory_gib} GiB RAM · {node.introduced_year}
                </p>
              </div>
              <button
                className={buttonClass}
                type="button"
                aria-label={`Use ${node.node_type}`}
                aria-pressed={selectedType === node.node_type}
                disabled={locked}
                onClick={() => onChoose(node.node_type)}
              >
                {selectedType === node.node_type ? 'Selected' : 'Use'}
              </button>
            </li>
          ))}
        </ul>
      )}
      <p className="text-xs text-secondary">
        Live counts from{' '}
        <a
          className={TEXT_LINK}
          href="https://www.cloudlab.us/portal-hardware.php"
          target="_blank"
          rel="noreferrer"
        >
          CloudLab public hardware inventory
        </a>
        .
      </p>
    </section>
  );
}

/** The CloudLab experiment each auto-scaled Host is created from. */
export default function CloudLabExperimentSettings({
  catalog,
  configuration,
  required,
  nodeTypes,
  bindings,
  nodeTypeBinding,
  onConfiguration,
  onNodeTypes,
  onBindings,
  onError,
}: {
  catalog: ComputeCatalog;
  configuration: CloudLabAutoscalingConfiguration;
  required: boolean;
  nodeTypes: string;
  bindings: string;
  nodeTypeBinding: string;
  onConfiguration: (
    change: (configuration: CloudLabAutoscalingConfiguration) => CloudLabAutoscalingConfiguration,
  ) => void;
  onNodeTypes: (value: string) => void;
  onBindings: (value: string) => void;
  onError: (message: string) => void;
}) {
  const locked = useFieldsLocked();
  const selectedType = selectedNodeType(bindings, nodeTypeBinding);
  const durationDefault = fieldDefault(catalog, 'cloudlab', 'duration');

  function choosePreferredNode(nodeType: string) {
    try {
      const current = parseBindings(bindings);
      onBindings(JSON.stringify({ ...current, [nodeTypeBinding]: nodeType }, null, 2));
    } catch {
      onError('Fix Profile parameters JSON before selecting a preferred node type.');
    }
  }

  function useOrderedPreferences() {
    try {
      const current = parseBindings(bindings);
      delete current[nodeTypeBinding];
      onBindings(JSON.stringify(current, null, 2));
    } catch {
      onError('Fix Profile parameters JSON before restoring the preferred order.');
    }
  }

  return (
    <Section level={3} title="CloudLab experiment">
      <>
        <FormField layout="setting" label="CloudLab project">
          <input
            className={inputClass}
            disabled={locked}
            required={required}
            maxLength={128}
            value={configuration.project ?? ''}
            onChange={(event) =>
              onConfiguration((current) => ({ ...current, project: event.target.value }))
            }
          />
        </FormField>
        <FormField layout="setting" label="Project group (optional)">
          <input
            className={inputClass}
            disabled={locked}
            maxLength={128}
            value={configuration.group ?? ''}
            onChange={(event) =>
              onConfiguration((current) => ({ ...current, group: event.target.value }))
            }
          />
        </FormField>
        <FormField layout="setting" label="Template project">
          <input
            className={inputClass}
            disabled={locked}
            required={required}
            maxLength={128}
            value={configuration.profile_project ?? ''}
            onChange={(event) =>
              onConfiguration((current) => ({
                ...current,
                profile_project: event.target.value,
              }))
            }
          />
        </FormField>
        <FormField layout="setting" label="Template name">
          <input
            className={inputClass}
            disabled={locked}
            required={required}
            maxLength={128}
            value={configuration.profile_name ?? ''}
            onChange={(event) =>
              onConfiguration((current) => ({
                ...current,
                profile_name: event.target.value,
              }))
            }
          />
        </FormField>
        <NumericField
          label="Initial duration (hours)"
          value={
            configuration.duration ?? (typeof durationDefault === 'number' ? durationDefault : 4)
          }
          min={1}
          max={168}
          onChange={(value) => onConfiguration((current) => ({ ...current, duration: value }))}
        />
        <FormField layout="setting" label="CloudLab SSH user">
          <input
            className={inputClass}
            disabled={locked}
            required={required}
            maxLength={64}
            autoComplete="off"
            value={configuration.ssh_username ?? ''}
            onChange={(event) =>
              onConfiguration((current) => ({
                ...current,
                ssh_username: event.target.value,
              }))
            }
          />
        </FormField>
      </>
      <NodeTypesField
        value={nodeTypes}
        hint=" Leave blank to use the profile’s hardware."
        onChange={onNodeTypes}
      />
      <FormField layout="setting" label="Node type profile parameter">
        <input
          className={inputClass}
          disabled={locked}
          required={required}
          maxLength={64}
          pattern="[A-Za-z][A-Za-z0-9_]{0,63}"
          value={nodeTypeBinding}
          onChange={(event) =>
            onConfiguration((current) => ({
              ...current,
              node_type_binding: event.target.value,
            }))
          }
        />
      </FormField>
      {selectedType && (
        <div className={`${FORM_ROW} flex flex-wrap items-center gap-3 text-sm text-foreground`}>
          <span>
            Hardware pinned to {selectedType} by profile parameter {nodeTypeBinding}.
          </span>
          <button
            className={buttonClass}
            type="button"
            disabled={locked}
            onClick={useOrderedPreferences}
          >
            Use ordered preferences
          </button>
        </div>
      )}
      <PreferredNodeInventory selectedType={selectedType} onChoose={choosePreferredNode} />
      <FormField layout="setting" label="Profile parameters (JSON object)">
        <textarea
          className={inputClass}
          disabled={locked}
          rows={4}
          spellCheck={false}
          value={bindings}
          onChange={(event) => onBindings(event.target.value)}
        />
      </FormField>
      <RegisteredHostKeys />
    </Section>
  );
}
