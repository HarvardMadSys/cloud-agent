import type { McpBindingApi, McpBindingRequest, McpPolicy } from '@/lib/api/mcp';

/** What a change to one server of a task sends. */
export function bindingRequest(binding: McpBindingApi): McpBindingRequest {
  return {
    connection_id: binding.connection_id,
    alias: binding.alias,
    enabled: binding.enabled,
    use_defaults: binding.selection_pending,
    tools: binding.tools,
    resources: binding.resources,
    prompts: binding.prompts,
  };
}

/**
 * The binding turned on or off, its permissions unchanged. Only a server without any rule starts
 * out allowing every tool; one that denies all it has rules for is for the service to refuse.
 */
export function switched(binding: McpBindingApi, enabled: boolean): McpBindingApi {
  const chosen = [binding.tools, binding.resources, binding.prompts].some(
    (rules) => Object.keys(rules).length > 0,
  );
  return {
    ...binding,
    enabled,
    selection_pending: binding.selection_pending || (enabled && !chosen),
  };
}

/** The denials among `stored` whose names `shown` leaves out: the server does not list them now. */
export function unlistedDenials(
  stored: Record<string, McpPolicy>,
  shown: Record<string, McpPolicy>,
): Record<string, McpPolicy> {
  return Object.fromEntries(
    Object.entries(stored).filter(
      ([name, policy]) => policy === 'deny' && !Object.hasOwn(shown, name),
    ),
  );
}
