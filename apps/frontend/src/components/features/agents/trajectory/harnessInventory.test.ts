import { describe, expect, it } from 'vitest';

import { harnessOf } from './harnessInventory';

describe('harnessOf', () => {
  it('reads what the runtime reported about the session it started', () => {
    expect(
      harnessOf({
        runtime_version: '2.1.220',
        model: 'glm-5.1',
        harness: {
          tools: ['Bash', 'Read'],
          tools_truncated: true,
          mcp_servers: [{ name: ' relay ', status: 'connected' }],
          permission_mode: 'acceptEdits',
        },
      }),
    ).toEqual({
      runtimeVersion: '2.1.220',
      model: 'glm-5.1',
      permissionMode: 'acceptEdits',
      tools: ['Bash', 'Read'],
      toolsTruncated: true,
      mcpServers: [{ name: 'relay', status: 'connected' }],
    });
  });

  it('reads no inventory from a payload without one, or from a value that is not a record', () => {
    for (const harness of [undefined, null, '', '{"tools": ["Bash"]}', 7, true, ['Bash']]) {
      expect(harnessOf({ phase: 'init', model: 'glm-5.1', harness })).toBeNull();
    }
  });

  it('reads no inventory that names no tool, no server and no permission mode', () => {
    expect(harnessOf({ harness: {} })).toBeNull();
    expect(
      harnessOf({ harness: { tools: [], mcp_servers: [], permission_mode: '  ' } }),
    ).toBeNull();
    expect(
      harnessOf({ harness: { tools: 'Bash', mcp_servers: {}, permission_mode: 7 } }),
    ).toBeNull();
  });

  it('opens on any one of a tool, a server or a permission mode', () => {
    expect(harnessOf({ harness: { tools: ['Bash'] } })?.tools).toEqual(['Bash']);
    expect(harnessOf({ harness: { mcp_servers: [{ name: 'relay' }] } })?.mcpServers).toEqual([
      { name: 'relay', status: null },
    ]);
    expect(harnessOf({ harness: { permission_mode: ' plan ' } })?.permissionMode).toBe(' plan ');
  });

  it('keeps only the tools and servers sent in the stated shape, in their order', () => {
    const inventory = harnessOf({
      harness: {
        tools: ['Read', 7, null, '', '  ', { name: 'Edit' }, 'Bash'],
        mcp_servers: [
          { status: 'connected' },
          'relay',
          { name: '   ' },
          { name: 7 },
          { name: 'docs', status: 3 },
          { name: 'relay', status: 'failed' },
        ],
      },
    });
    expect(inventory?.tools).toEqual(['Read', 'Bash']);
    expect(inventory?.mcpServers).toEqual([
      { name: 'docs', status: null },
      { name: 'relay', status: 'failed' },
    ]);
  });

  it('reads the version, model and truncation only as recorded', () => {
    expect(
      harnessOf({
        runtime_version: 2,
        model: { id: 'glm-5.1' },
        harness: { tools: ['Bash'], tools_truncated: 'yes' },
      }),
    ).toEqual({
      runtimeVersion: null,
      model: null,
      permissionMode: null,
      tools: ['Bash'],
      toolsTruncated: false,
      mcpServers: [],
    });
  });
});
