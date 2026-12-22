import type { McpInvocationApi, McpInvocationsApi } from '@/lib/api/mcp';

export function invocationPage(invocations: McpInvocationApi[] = []): McpInvocationsApi {
  return { invocations, has_more: false, next_before_id: null };
}

export function mcpInvocation(overrides: Partial<McpInvocationApi> = {}): McpInvocationApi {
  return {
    id: 1,
    connection_id: 1,
    connection_label: null,
    capability_name: 'tool',
    capability_kind: 'tool',
    capability_description: null,
    capability_annotations: {},
    status: 'pending',
    always_allow_status: null,
    arguments: {},
    created_at: null,
    expires_at: null,
    guidance: '',
    ...overrides,
  };
}
