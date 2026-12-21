import { describe, expect, it } from 'vitest';

import { TEMPORARY_WORKSPACE } from '@/lib/temporaryWorkspace';
import { newTaskRequest, type NewTaskChoices } from './newTaskRequest';

const NOTHING_CHOSEN: NewTaskChoices = {
  temporary: false,
  repo: 'owner/repository',
  chosenSkills: null,
  attachments: { ids: [] },
  mcp: { bindings: [] },
  ssh: { serverIds: [] },
  plugins: [],
  runtime: 'claude-code',
  requestFields: { model: 'model-a', model_connection_id: 'mconn_a' },
  branch: '',
  environmentSelection: null,
  effort: '',
};

const SKILLS = [
  { id: 9, name: 'Review', description: '', revision: 1 },
  { id: 10, name: 'Tests', description: '', revision: 2 },
];
const BINDING = { connection_id: 1, enabled: true, tools: { search: 'allow' as const } };
const PLUGIN = { plugin: 'review@market', marketplace: 'owner/market' };
const ENVIRONMENT = { environment_id: 'env', environment_revision: 4, global_revision: 2 };

const EVERYTHING_CHOSEN: NewTaskChoices = {
  temporary: false,
  repo: 'owner/repository',
  chosenSkills: SKILLS,
  attachments: { ids: [41, 42] },
  mcp: { bindings: [BINDING] },
  ssh: { serverIds: ['srv'] },
  plugins: [PLUGIN],
  runtime: 'codex',
  requestFields: { model: 'model-b', model_connection_id: 'mconn_b' },
  branch: 'dev',
  environmentSelection: ENVIRONMENT,
  effort: 'high',
};

describe('newTaskRequest', () => {
  it('names the repository, the prompt, the agent and the model when nothing else is chosen', () => {
    expect(JSON.stringify(newTaskRequest(NOTHING_CHOSEN, 'Fix it'))).toBe(
      '{"repo":"owner/repository","task_prompt":"Fix it","runtime":"claude-code",' +
        '"model":"model-a","model_connection_id":"mconn_a"}',
    );
  });

  it('sends every choice, in this order', () => {
    expect(
      JSON.stringify(newTaskRequest(EVERYTHING_CHOSEN, 'Ship it', { objective: 'Ship it' })),
    ).toBe(
      '{"repo":"owner/repository","task_prompt":"Ship it","skill_ids":[9,10],' +
        '"attachment_ids":[41,42],' +
        '"mcp_bindings":[{"connection_id":1,"enabled":true,"tools":{"search":"allow"}}],' +
        '"ssh_server_ids":["srv"],' +
        '"plugins":[{"plugin":"review@market","marketplace":"owner/market"}],' +
        '"goal":{"objective":"Ship it"},"runtime":"codex","model":"model-b",' +
        '"model_connection_id":"mconn_b","base_ref":"dev","environment_id":"env",' +
        '"environment_revision":4,"global_revision":2,"reasoning_effort":"high"}',
    );
  });

  it('sends a null repository for the temporary workspace', () => {
    const request = newTaskRequest(
      { ...NOTHING_CHOSEN, temporary: true, repo: TEMPORARY_WORKSPACE },
      'Write hello.py',
    );
    expect(request.repo).toBeNull();
  });

  it('sends an empty skill list when the owner switched every skill off', () => {
    expect(newTaskRequest({ ...NOTHING_CHOSEN, chosenSkills: [] }, 'Fix it')).toHaveProperty(
      'skill_ids',
      [],
    );
  });

  it('sends a model with no connection without a connection id', () => {
    const request = newTaskRequest({ ...NOTHING_CHOSEN, requestFields: { model: 'm' } }, 'Fix');
    expect(request.model).toBe('m');
    expect(request).not.toHaveProperty('model_connection_id');
  });

  it('sends the runtime even when none is chosen', () => {
    expect(newTaskRequest({ ...NOTHING_CHOSEN, runtime: '' }, 'Fix it')).toHaveProperty(
      'runtime',
      '',
    );
  });

  it('sends the prompt as given', () => {
    expect(newTaskRequest(NOTHING_CHOSEN, '  Fix it ').task_prompt).toBe('  Fix it ');
  });

  // Every combination of the choices, against the order the request lists its
  // keys in and the condition under which each is sent.
  const KEY_ORDER = [
    'repo',
    'task_prompt',
    'skill_ids',
    'attachment_ids',
    'mcp_bindings',
    'ssh_server_ids',
    'plugins',
    'goal',
    'runtime',
    'model',
    'model_connection_id',
    'base_ref',
    'environment_id',
    'environment_revision',
    'global_revision',
    'reasoning_effort',
  ];

  const VARIANTS = {
    where: [
      { temporary: false, repo: 'owner/repository' },
      { temporary: true, repo: TEMPORARY_WORKSPACE },
    ],
    chosenSkills: [null, [], SKILLS],
    attachments: [{ ids: [] }, { ids: [41] }],
    mcp: [{ bindings: [] }, { bindings: [BINDING] }],
    ssh: [{ serverIds: [] }, { serverIds: ['srv'] }],
    plugins: [[], [PLUGIN]],
    requestFields: [{ model: 'model-a' }, { model: 'model-a', model_connection_id: 'mconn_a' }],
    branch: ['', 'dev'],
    environmentSelection: [null, ENVIRONMENT, { ...ENVIRONMENT, environment_id: null }],
    effort: ['', 'high'],
    goal: [undefined, { objective: 'Ship it' }],
  } as const;

  type Combination = {
    [Key in keyof typeof VARIANTS]: (typeof VARIANTS)[Key][number];
  };

  function combinations(): Combination[] {
    let all: Record<string, unknown>[] = [{}];
    for (const [key, values] of Object.entries(VARIANTS)) {
      all = all.flatMap((partial) =>
        (values as readonly unknown[]).map((value) => ({ ...partial, [key]: value })),
      );
    }
    return all as Combination[];
  }

  function expectedFields(c: Combination): Record<string, unknown> {
    const fields: Record<string, unknown> = {
      repo: c.where.temporary ? null : c.where.repo,
      task_prompt: 'Ship it',
      runtime: 'codex',
      model: c.requestFields.model,
    };
    if (c.chosenSkills !== null) fields.skill_ids = c.chosenSkills.map((skill) => skill.id);
    if (c.attachments.ids.length > 0) fields.attachment_ids = c.attachments.ids;
    if (c.mcp.bindings.length > 0) fields.mcp_bindings = c.mcp.bindings;
    if (c.ssh.serverIds.length > 0) fields.ssh_server_ids = c.ssh.serverIds;
    if (c.plugins.length > 0) fields.plugins = c.plugins;
    if (c.goal !== undefined) fields.goal = c.goal;
    if ('model_connection_id' in c.requestFields) {
      fields.model_connection_id = c.requestFields.model_connection_id;
    }
    if (c.branch !== '') fields.base_ref = c.branch;
    if (c.environmentSelection !== null) Object.assign(fields, c.environmentSelection);
    if (c.effort !== '') fields.reasoning_effort = c.effort;
    return fields;
  }

  it('sends each choice under its own condition, in one order, for every combination', () => {
    const all = combinations();
    expect(all).toHaveLength(2 * 3 * 2 * 2 * 2 * 2 * 2 * 2 * 3 * 2 * 2);
    for (const c of all) {
      const request = newTaskRequest(
        {
          ...c.where,
          chosenSkills: c.chosenSkills === null ? null : [...c.chosenSkills],
          attachments: { ids: [...c.attachments.ids] },
          mcp: { bindings: [...c.mcp.bindings] },
          ssh: { serverIds: [...c.ssh.serverIds] },
          plugins: [...c.plugins],
          runtime: 'codex',
          requestFields: { ...c.requestFields },
          branch: c.branch,
          environmentSelection: c.environmentSelection && { ...c.environmentSelection },
          effort: c.effort,
        },
        'Ship it',
        c.goal,
      );
      const fields = expectedFields(c);
      const label = JSON.stringify(c);
      expect(request, label).toEqual(fields);
      expect(Object.keys(request), label).toEqual(KEY_ORDER.filter((key) => key in fields));
    }
  });
});
