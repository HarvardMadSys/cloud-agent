import type { McpInvocationApi, McpInvocationsApi } from '@/lib/api/mcp';

/** One page of calls, the last one: nothing older to read. */
export function invocationPage(invocations: McpInvocationApi[] = []): McpInvocationsApi {
  return { invocations, has_more: false, next_before_id: null };
}

/** A pending tool call with nothing yet decided, recorded or described about it. */
export function mcpInvocation(overrides: Partial<McpInvocationApi> = {}): McpInvocationApi {
  return {
    id: 1,
    job_id: 'ajob_1',
    attempt_id: null,
    thread_id: 'thread-1',
    thread_title: null,
    connection_id: 1,
    connection_label: null,
    capability_name: 'tool',
    capability_kind: 'tool',
    capability_description: null,
    capability_annotations: {},
    status: 'pending',
    always_allow_status: null,
    arguments_digest: 'digest',
    arguments: {},
    created_at: null,
    expires_at: null,
    decided_at: null,
    result_summary: null,
    guidance: '',
    ...overrides,
  };
}
