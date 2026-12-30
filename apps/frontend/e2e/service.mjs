// HTTP contract fixtures. Unknown API calls fail visibly, so that a new UI dependency cannot
// silently pass.
import { apply } from '../src/lib/trajectory/apply.ts';

const timestamp = '2026-10-17T00:00:00Z';
const connectionId = `mconn_${'f'.repeat(32)}`;
const connection = {
  id: connectionId,
  name: 'Fixture provider',
  models: ['fixture-model'],
  model_runtimes: { 'fixture-model': ['codex'] },
  model_efforts: {
    'fixture-model': { codex: { status: 'unknown', levels: [], reason: 'not_read' } },
  },
};

/**
 * Settings and Admin read what their other pages open with ahead of a click (`settingsPreload.ts`,
 * `adminPreload.ts`), as the account menu does for Usage (`usePreloadedUsage.ts`), and take no
 * answer for an answer. A spec that opens one of those pages routes its reads itself
 * (`settingsFixtures.ts`, `usageFixtures.ts`, `adminTabFixtures.ts`).
 */
const READ_AHEAD = new Set([
  '/admin/agent/admin-tokens',
  '/admin/agent/audit-log',
  '/admin/agent/compute-autoscaling/cloudlab',
  '/admin/agent/compute-connections',
  '/admin/agent/compute-operations',
  '/admin/agent/compute-providers',
  '/admin/agent/configuration',
  '/admin/agent/configuration/history',
  '/admin/agent/conversations',
  '/admin/agent/database-backup',
  '/admin/agent/database/tables',
  '/admin/agent/operator-model-connections',
  '/admin/agent/overview',
  '/admin/agent/overview/security-checks',
  '/admin/agent/runner-hosts',
  '/admin/agent/sandboxes',
  '/admin/agent/servers',
  '/admin/agent/startups',
  '/admin/agent/teams',
  '/v1/admin/account-mail',
  '/v1/admin/accounts',
  '/v1/admin/accounts/listed-administrators',
  '/v1/admin/accounts/lookup',
  '/v1/auth/account',
  '/v1/auth/options',
  '/v1/agent/integrations',
  '/v1/agent/memories',
  '/v1/agent/memories/projects',
  '/v1/agent/teams',
  '/v1/agent/team-join-requests',
  '/v1/agent/usage/containers',
  '/v1/agent/usage/resources',
  '/v1/agent/usage/tokens',
  '/v1/agent/usage/context',
]);

function job(id, prompt = id) {
  return {
    id,
    title: prompt,
    task_prompt: prompt,
    repo: 'fixture/repository',
    thread_id: `thread-${id}`,
    parent_job_id: null,
    turn_no: 1,
    runtime: 'codex',
    model: 'fixture-model',
    model_connection_id: connectionId,
    state: 'succeeded',
    conversation_state: 'idle',
    native_state: 'ready',
    sandbox_id: 'fixture-workspace',
    workspace_shared: true,
    native_fork_available: true,
    context_status: 'live',
    resident_state: 'live',
    cancel_requested: false,
    current_attempt_id: null,
    base_sha: 'a'.repeat(40),
    output_branch: `agent/thread-${id}`,
    published_pr_url: null,
    detail: null,
    metadata: {},
    revision: 1,
    thread_revision: 1,
    created_at: timestamp,
    updated_at: timestamp,
    archived_at: null,
    pinned_at: null,
  };
}
function json(res, body, status = 200) {
  res.writeHead(status, { 'Content-Type': 'application/json', 'Cache-Control': 'no-store' });
  res.end(JSON.stringify(body));
}
async function body(req) {
  const chunks = [];
  for await (const chunk of req) chunks.push(chunk);
  return JSON.parse(Buffer.concat(chunks).toString() || '{}');
}

function usage(counts = {}, source = null) {
  return {
    runtime: {
      source: 'runtime',
      input_tokens: null,
      output_tokens: null,
      cache_read_tokens: null,
      cache_write_tokens: null,
      reasoning_tokens: null,
      prompt_tokens: null,
      ...counts,
    },
    source,
    version: null,
  };
}
function frame(event, data, id) {
  return `${id === undefined ? '' : `id: ${id}\n`}event: ${event}\ndata: ${JSON.stringify(data)}\n\n`;
}
function turnsOf(jobs, threadId) {
  return [...jobs.values()]
    .filter((item) => item.thread_id === threadId)
    .sort((a, b) => a.turn_no - b.turn_no);
}

/** The record that says all of a span at once. */
const opening = ({ started_at: at, ...span }) => ({ record: 'open', at, ...span });
/** The spans that a log adds up to. */
function spansOf(records) {
  const spans = new Map();
  for (const record of records) {
    const span = apply(spans.get(record.no), record);
    if (span) spans.set(record.no, span);
  }
  return [...spans.values()];
}
const recordFrame = (record) => frame('record', record, `${record.attempt_id}.${record.seq}`);
const OVER = new Set(['succeeded', 'failed', 'cancelled']);

export function createFixture() {
  let state;
  const held = new Map();
  const streams = new Set();
  const changeStreams = new Set();
  /** The open streams of turns, by job, each with how it last told that the turn stands. */
  const turnStreams = new Map();
  function close() {
    for (const { res } of held.values()) res.destroy();
    held.clear();
    for (const res of streams) res.end();
    streams.clear();
    changeStreams.clear();
    turnStreams.clear();
  }
  function reset() {
    close();
    state = {
      jobs: new Map([
        ['source', job('source', 'Source conversation')],
        ['other', job('other', 'Other conversation')],
      ]),
      receipts: new Map(),
      readReceipts: new Map(),
      readRevisions: new Map(),
      readRevision: 0,
      creates: [],
      forks: [],
      terminals: [],
      terminalStreams: 0,
      // What `/files` answers by path, for a spec that sets it with `configure`.
      files: null,
      delayCreate: false,
      dropCreate: false,
      delayFork: false,
      delayMessage: false,
      delayThread: false,
      messages: [],
      // Each attempt's head and the records of its log, by its id.
      attempts: new Map(),
      changes: {},
      usage: {},
      usageSource: {},
      changesLive: false,
      // How long nothing has changed, as the change stream's hello says; left out unless a spec sets it.
      changesQuietMs: undefined,
      // What `/v1/agent/service-load` answers; a spec sets it with `configure`.
      serviceLoad: 'normal',
      unknown: [],
    };
  }
  reset();
  const globalEnvironment = {
    id: null,
    name: 'Global',
    revision: 1,
    variables: [],
    setup_script: '',
    start_script: '',
  };
  function stream(req, res, content = ': connected\n\n', group) {
    res.writeHead(200, { 'Content-Type': 'text/event-stream', 'Cache-Control': 'no-store' });
    res.write(content);
    streams.add(res);
    group?.add(res);
    req.on('close', () => {
      streams.delete(res);
      group?.delete(res);
    });
  }
  function streamsOf(id) {
    if (!turnStreams.has(id)) turnStreams.set(id, new Map());
    return turnStreams.get(id);
  }
  function holdAttempt({ seq: _seq, spans = [], ...head }) {
    state.attempts.set(head.attempt_id, { head, records: [] });
    return addRecords(head.attempt_id, spans.map(opening));
  }
  /** Puts records at the end of an attempt's log, and returns them with their places. */
  function addRecords(id, records) {
    const log = state.attempts.get(id).records;
    const placed = records.map((record, index) => ({
      attempt_id: id,
      seq: log.length + index + 1,
      stored_at: record.at,
      ...record,
    }));
    log.push(...placed);
    return placed;
  }
  /** The attempts of some turns, the oldest first. The one a running turn names runs with it. */
  function attemptsOf(turns) {
    const rows = new Map(turns.map((turn) => [turn.id, turn]));
    return [...state.attempts.values()]
      .filter(({ head }) => rows.has(head.job_id))
      .sort((a, b) => a.head.attempt_id - b.head.attempt_id)
      .map(({ head, records }) => {
        const turn = rows.get(head.job_id);
        if (turn.current_attempt_id !== head.attempt_id) return { head, records };
        const started_at = head.started_at ?? turn.started_at ?? null;
        const running = turn.state === 'running' && { status: 'running', duration_ms: null };
        return { head: { ...head, started_at, ...running }, records };
      });
  }
  /**
   * Tells a turn's streams how its attempts stand and how it does, where they have not told that
   * yet, and between the two the `records` that were added. The stream of a turn that is over ends.
   */
  function tellTurn(id, records = [], to = [...streamsOf(id).keys()]) {
    const turn = state.jobs.get(id);
    if (!turn) return;
    const heads = attemptsOf([turn]).map(({ head: { job_id: _job, turn_no: _no, ...head } }) =>
      frame('attempt', head),
    );
    const { state: now, current_attempt_id, published_pr_url } = turn;
    const waiting_for_sign_in = turn.waiting_for_sign_in ?? false;
    const standing = { state: now, current_attempt_id, waiting_for_sign_in, published_pr_url };
    const said = { heads: heads.join(''), turn: frame('turn', standing) };
    for (const res of to) {
      const told = streamsOf(id).get(res);
      if (told.heads !== said.heads) res.write(said.heads);
      for (const record of records) res.write(recordFrame(record));
      if (told.turn !== said.turn) res.write(said.turn);
      streamsOf(id).set(res, said);
      if (OVER.has(now)) res.end();
    }
  }
  async function handle(req, res) {
    const url = new URL(req.url, 'http://fixture.invalid');
    const path = url.pathname;
    if (path === '/__fixture/health') {
      json(res, { ready: true });
      return true;
    }
    if (path === '/__fixture/reset') {
      reset();
      json(res, {});
      return true;
    }
    if (path === '/__fixture/config') {
      // `jobs` changes the named jobs' fields, and adds a named job it does not have. `attempts`
      // are held in place of those with their ids.
      const { jobs = {}, attempts = [], ...settings } = await body(req);
      Object.assign(state, settings);
      for (const [id, fields] of Object.entries(jobs)) {
        state.jobs.set(id, Object.assign(state.jobs.get(id) ?? job(id), fields));
      }
      attempts.forEach(holdAttempt);
      for (const id of turnStreams.keys()) tellTurn(id);
      json(res, {});
      return true;
    }
    // What the log of a job's attempt gains, on the job's open streams and for a reload too; with
    // `drop` those streams break off. Also the job's usage and any `changes` (`{ event, data }`),
    // on the owner's change streams.
    if (path === '/__fixture/emit') {
      const said = await body(req);
      const { job: id, records = [], drop, usage: counts, source = null, changes = [] } = said;
      if (records.length > 0) {
        const { current_attempt_id: current, turn_no } = state.jobs.get(id);
        const attempt_id = current ?? 1;
        const isHeld = state.attempts.has(attempt_id);
        if (!isHeld) holdAttempt({ attempt_id, attempt_no: 1, job_id: id, turn_no });
        tellTurn(id, addRecords(attempt_id, records));
      }
      if (drop) for (const res of streamsOf(id).keys()) res.end();
      for (const res of changeStreams) {
        for (const { event, data } of changes) res.write(frame(event, data));
      }
      if (counts) {
        state.usage[id] = counts;
        state.usageSource[id] = source;
        for (const res of changeStreams) {
          res.write(frame('usage', { id, usage: usage(counts, source) }));
        }
      }
      json(res, { streams: streamsOf(id).size, changeStreams: changeStreams.size });
      return true;
    }
    if (path === '/__fixture/state') {
      json(res, {
        creates: state.creates,
        forks: state.forks,
        messages: state.messages,
        pending: [...held.keys()],
        terminals: state.terminals.map(({ id }) => id),
        terminalStreams: state.terminalStreams,
        readReceipts: [...state.readReceipts.values()],
        unknown: state.unknown,
      });
      return true;
    }
    if (path === '/__fixture/release') {
      const { key, fail = false } = await body(req);
      const pending = held.get(key);
      if (!pending) {
        json(res, { error: `No held response: ${key}` }, 409);
        return true;
      }
      held.delete(key);
      if (!fail) pending.commit?.();
      json(
        pending.res,
        fail ? { detail: 'Delayed operation failed' } : pending.value,
        fail ? 503 : 201,
      );
      json(res, {});
      return true;
    }
    if (!path.startsWith('/api/')) return false;
    const api = path.slice(4);
    if (api === '/healthz') json(res, { status: 'ok' });
    else if (api === '/v1/session/me')
      json(res, {
        id: 'browser-owner',
        agent_access: { allowed: true, permissions: ['agent.use'] },
      });
    else if (api === '/v1/agent/config')
      json(res, {
        skill_limits: {
          max_selected: 16,
          max_selection_bytes: 128 * 1024,
          max_skill_bytes: 64 * 1024,
          max_name_length: 80,
          max_description_length: 1024,
        },
        goal_limits: { max_objective_chars: 4000 },
        attachment_limits: {
          max_files: 50,
          max_file_bytes: 5 * 1024 * 1024,
          max_total_bytes: 20 * 1024 * 1024,
          max_path_length: 512,
        },
        repos: ['fixture/repository'],
        runtimes: ['codex'],
        mcp_runtimes: ['codex'],
        goal_runtimes: ['codex'],
        plugin_runtimes: [],
        runtime_reasoning_efforts: {},
        default_model: 'fixture-model',
        default_model_connection_id: connectionId,
        model_connections_enabled: true,
        model_connection_required: false,
        disabled_model_connections: 0,
        model_connections: [connection],
        provided_sources: [],
        subscription_sources: [],
        sign_in_only_runtimes: [],
        kept_sign_in_runtimes: [],
        model_sign_in: null,
        kept_models: false,
        vscode_enabled: false,
        weather_enabled: false,
        github_connected: true,
        github_install_url: null,
        github_load_status: 'ready',
      });
    else if (api === '/v1/auth/account/locale' && req.method === 'PUT')
      json(res, { locale: null, chosen_at: null });
    // Read again after a save of its names and links: they are as the server was started with.
    else if (api === '/v1/agent/site-config')
      json(res, {
        branding: {
          appName: 'Browser Regression Fixture',
          orgName: '',
          orgUrl: '',
          statusUrl: '',
          docsUrl: '',
          contactUrl: '',
        },
        content: { sourceUrl: '', team: [] },
      });
    else if (api === '/v1/agent/branches')
      json(res, { branches: ['main'], default_branch: 'main' });
    else if (api === '/v1/agent/profile')
      json(res, {
        email: 'browser@example.invalid',
        first_name: 'Browser',
        last_name: '',
        image_data_url: null,
        companion: 'pikachu',
        companion_chosen: false,
        companion_data_url: null,
        revision: 1,
      });
    // Read ahead for a newcomer. A spec that opens the shelf brings its own pictures.
    else if (api === '/v1/agent/profile/companions') json(res, { companions: [] });
    else if (api === '/v1/agent/insights') json(res, { avatar: null, suggestions: [] });
    else if (api === '/v1/agent/queue-status')
      json(res, {
        stalled: null,
        at_running_turn_cap: false,
        waits_for_server_update: false,
        waits_for_removed_server: false,
        waits_for_disk_space: false,
        sandbox_restore_failed: false,
      });
    else if (api === '/v1/agent/service-load') json(res, { level: state.serviceLoad });
    else if (api === '/admin/agent/queue-status')
      json(res, {
        alarm: '',
        queue: {},
        servers_to_update: [],
        removed_servers: [],
        checked_at: new Date().toISOString(),
      });
    else if (api === '/v1/agent/skills') json(res, { skills: [] });
    else if (api === '/v1/agent/ssh-servers') json(res, { servers: [] });
    else if (api === '/v1/agent/subscription-logins') json(res, { kept: [] });
    else if (api === '/v1/agent/model-connections' && req.method === 'GET')
      json(res, {
        configured: true,
        enabled: true,
        checks_per_hour: 20,
        max_models: 16,
        connections: [],
      });
    else if (api === '/v1/agent/model-connections/kept-models') json(res, { offers: [] });
    else if (api === '/v1/agent/mcp/connections') json(res, { connections: [] });
    else if (api === '/v1/agent/environments')
      json(res, { environments: [], globals: globalEnvironment, snapshots_enabled: false });
    else if (api === '/v1/agent/projects')
      json(res, {
        projects: [
          {
            repo: 'fixture/repository',
            task_count: state.jobs.size,
            active_count: 0,
            last_activity_at: timestamp,
            refresh_token: [...state.jobs.keys()].join(' '),
            membership_token: [...state.jobs.keys()].join(' '),
          },
        ],
      });
    else if (api === '/v1/agent/conversations/read-receipts') {
      const changed = [];
      if (req.method === 'POST') {
        for (const receipt of (await body(req)).receipts) {
          const item = state.jobs.get(receipt.job_id);
          if (!item || receipt.attempt_id !== item.current_attempt_id) continue;
          const canonical = { ...receipt, thread_id: item.thread_id, turn_no: item.turn_no };
          if (JSON.stringify(state.readReceipts.get(item.thread_id)) === JSON.stringify(canonical))
            continue;
          state.readReceipts.set(item.thread_id, canonical);
          state.readRevisions.set(item.thread_id, ++state.readRevision);
          changed.push(canonical);
        }
      }
      const cursor = Number(url.searchParams.get('cursor') ?? 0);
      const updated = [...state.readReceipts.values()].filter(
        (receipt) => state.readRevisions.get(receipt.thread_id) > cursor,
      );
      json(res, {
        user_id: 'browser-owner',
        receipts: req.method === 'POST' ? changed : updated,
        next_cursor: null,
        sync_cursor: req.method === 'POST' ? null : String(state.readRevision),
      });
    } else if (api === '/v1/agent/conversations')
      json(res, {
        conversations: [...state.jobs.values()].map((item) => ({
          job: item,
          title: item.title,
          archived: false,
          last_activity_at: item.updated_at,
          forked_from_thread_id: state.jobs.get(item.forked_from_job_id)?.thread_id ?? null,
        })),
        next_cursor: null,
      });
    else if (api === '/v1/agent/jobs' && req.method === 'POST') {
      const input = await body(req);
      const key = req.headers['idempotency-key'];
      const fingerprint = JSON.stringify(input);
      const prior = state.receipts.get(key);
      if (prior && prior.fingerprint !== fingerprint) {
        json(
          res,
          { detail: { error: { type: 'idempotency_conflict', message: 'Different submission' } } },
          409,
        );
      } else {
        const value = prior?.value ?? job(`created-${state.creates.length + 1}`, input.task_prompt);
        if (!prior) {
          state.receipts.set(key, { fingerprint, value });
          state.jobs.set(value.id, value);
          state.creates.push({ id: value.id, key, prompt: input.task_prompt });
        }
        if (state.delayCreate) {
          state.delayCreate = false;
          held.set('create', { res, value });
        } else if (state.dropCreate) {
          state.dropCreate = false;
          // Start a response, then close before the advertised body arrives. Destroying a reused
          // socket before headers can make Chromium resend the POST, hiding the ambiguous response
          // from the UI.
          res.writeHead(201, {
            'Content-Type': 'application/json',
            'Content-Length': '1024',
            Connection: 'close',
          });
          res.end('{');
        } else json(res, value, 201);
      }
    } else if (/^\/v1\/agent\/jobs\/[^/]+\/fork$/.test(api) && req.method === 'POST') {
      const source = state.jobs.get(api.split('/')[4]);
      const own = (await body(req)).workspace === 'own';
      const id = `fork-${state.forks.length + 1}`;
      const value = {
        ...job(id, source.task_prompt),
        title: `${source.title} (fork)`,
        turn_no: source.turn_no,
        forked_from_job_id: source.id,
        fork_anchor_job_id: source.id,
        sandbox_id: own ? `workspace-of-${id}` : source.sandbox_id,
        fork_files: own ? 'then' : null,
      };
      state.jobs.set(value.id, value);
      state.forks.push(value.id);
      if (state.delayFork) held.set('fork', { res, value });
      else json(res, value, 201);
    } else if (/^\/v1\/agent\/jobs\/[^/]+$/.test(api)) {
      const value = state.jobs.get(api.split('/').at(-1));
      json(res, value ?? { detail: 'Unknown job' }, value ? 200 : 404);
    } else if (/^\/v1\/agent\/threads\/[^/]+\/messages$/.test(api) && req.method === 'POST') {
      const threadId = api.split('/')[4];
      const input = await body(req);
      const key = req.headers['idempotency-key'];
      const fingerprint = JSON.stringify(input);
      const prior = state.receipts.get(key);
      if (prior && prior.fingerprint !== fingerprint) {
        json(
          res,
          { detail: { error: { type: 'idempotency_conflict', message: 'Different submission' } } },
          409,
        );
        return true;
      }
      const latest = turnsOf(state.jobs, threadId).at(-1);
      const value = prior?.value ?? {
        pending: null,
        job: {
          ...latest,
          id: `followup-${state.messages.length + 1}`,
          task_prompt: input.prompt,
          parent_job_id: latest.id,
          turn_no: latest.turn_no + 1,
          state: 'queued',
          conversation_state: 'queued',
        },
      };
      // A held send lands only when it is released without failing.
      const commit = () => {
        if (prior) return;
        state.receipts.set(key, { fingerprint, value });
        state.jobs.set(value.job.id, value.job);
        state.messages.push({ id: value.job.id, key, prompt: input.prompt });
      };
      if (state.delayMessage) {
        state.delayMessage = false;
        held.set('message', { res, value, commit });
      } else {
        commit();
        json(res, value, 201);
      }
    } else if (/^\/v1\/agent\/threads\/[^/]+\/messages$/.test(api)) {
      const threadId = api.split('/')[4];
      const value = turnsOf(state.jobs, threadId).at(-1);
      json(res, {
        thread_id: threadId,
        pending_messages: [],
        queue_paused_reason: null,
        latest_job_id: value.id,
        latest_turn_no: value.turn_no,
        latest_job_state: value.state,
      });
    } else if (/^\/v1\/agent\/mcp\/threads\/[^/]+\/bindings$/.test(api))
      json(res, { bindings: [] });
    else if (/^\/v1\/agent\/jobs\/[^/]+\/usage$/.test(api)) {
      const id = api.split('/')[4];
      json(res, usage(state.usage[id], state.usageSource[id]));
    } else if (/^\/v1\/agent\/jobs\/[^/]+\/git\/metadata$/.test(api)) {
      const queued = state.jobs.get(api.split('/')[4])?.state === 'queued';
      const changes = queued ? [] : (state.changes[api.split('/')[4]] ?? []);
      json(res, {
        available: !queued,
        revision: queued ? null : 'a'.repeat(64),
        branch: queued ? '' : 'main',
        changes,
        change_count: changes.length,
      });
    } else if (/^\/v1\/agent\/jobs\/[^/]+\/git$/.test(api)) {
      const changes = state.changes[api.split('/')[4]] ?? [];
      json(res, {
        available: true,
        revision: 'a'.repeat(64),
        branch: 'main',
        changes,
        change_count: changes.length,
        patch: changes.map(({ path }) => `diff --git a/${path} b/${path}`).join('\n'),
        commits: [],
      });
    } else if (/\/thread$/.test(api) && !state.jobs.has(api.split('/')[4])) {
      // A row a test lists by itself, whose conversation the task list reads ahead.
      json(res, { detail: 'Unknown job' }, 404);
    } else if (/\/thread$/.test(api)) {
      const value = state.jobs.get(api.split('/')[4]);
      const jobs = turnsOf(state.jobs, value.thread_id);
      const thread = {
        thread_id: value.thread_id,
        title: value.title,
        repo: value.repo,
        jobs,
        messages: jobs.map((item, index) => ({
          id: index + 1,
          role: 'user',
          content: item.task_prompt,
          job_id: item.id,
          created_at: timestamp,
        })),
      };
      if (state.delayThread && value.turn_no > 1) {
        state.delayThread = false;
        held.set('thread', { res, value: thread });
      } else json(res, thread);
    } else if (/\/thread\/trajectory$/.test(api)) {
      const value = state.jobs.get(api.split('/')[4]);
      const after = Number(url.searchParams.get('after') ?? 0);
      const attempts = attemptsOf(turnsOf(state.jobs, value?.thread_id))
        .filter(({ head }) => head.attempt_id > after)
        .map(({ head, records }) => ({ ...head, seq: records.length, spans: spansOf(records) }));
      // The newest first.
      if (value) json(res, { attempts: attempts.reverse(), next: null });
      else json(res, { detail: 'Unknown job' }, 404);
    } else if (/\/attempts\/\d+\/records$/.test(api)) {
      const after = Number(url.searchParams.get('after') ?? 0);
      const spans = url.searchParams.getAll('span').map(Number);
      const { records } = state.attempts.get(Number(api.split('/')[6])) ?? { records: [] };
      const asked = records.filter(
        ({ seq, no }) => seq > after && (spans.length === 0 || spans.includes(no)),
      );
      json(res, { records: asked, has_more: false, whole: true });
    } else if (/\/thread\/environment$/.test(api))
      json(res, {
        binding_id: 'binding-source',
        environment_id: null,
        environment_name: null,
        variables: [],
        setup_script: '',
        start_script: '',
        actions: [],
        steps: [],
      });
    else if (/\/thread\/stats$/.test(api)) json(res, { detail: 'No stats' }, 404);
    else if (/\/thread\/model-ttft$/.test(api)) json(res, { detail: 'No thread' }, 404);
    // One that only passes through the tab may leave before or after this request.
    else if (/\/thread\/context$/.test(api)) json(res, { detail: 'No context' }, 404);
    else if (/\/attempts\/\d+\/trajectory$/.test(api)) json(res, { detail: 'No attempt' }, 404);
    else if (state.files && /\/files$/.test(api) && req.method === 'GET') {
      const file = state.files[url.searchParams.get('path') ?? ''];
      json(res, file ?? { detail: 'Not found' }, file ? 200 : 404);
    } else if (/\/terminals$/.test(api) && req.method === 'GET')
      json(res, { terminals: state.terminals, max_sessions: 4 });
    else if (/\/terminals\/open$/.test(api) && req.method === 'POST') {
      const terminal = {
        id: `terminal-${state.terminals.length + 1}`,
        shell: 'bash',
        state: 'running',
        cwd: '/workspace',
        rows: 24,
        cols: 80,
        last_seq: 0,
      };
      state.terminals.push(terminal);
      state.terminalStreams += 1;
      stream(req, res, `event: session\ndata: ${JSON.stringify(terminal)}\n\n`);
    } else if (/\/terminals\/[^/]+\/(input|resize)$/.test(api)) json(res, {});
    else if (/\/terminals\/[^/]+$/.test(api) && req.method === 'DELETE') {
      state.terminals = state.terminals.filter(({ id }) => id !== api.split('/').at(-1));
      json(res, {});
    } else if (/\/terminals\/[^/]+\/stream$/.test(api)) {
      state.terminalStreams += 1;
      stream(req, res);
    } else if (/^\/v1\/agent\/jobs\/[^/]+\/trajectory\/stream$/.test(api)) {
      const id = api.split('/')[4];
      const [attempt, seq] = url.searchParams.get('after').split('.').map(Number);
      const records = attemptsOf([state.jobs.get(id)])
        .flatMap((held) => held.records)
        .filter((one) => one.attempt_id > attempt || (one.attempt_id === attempt && one.seq > seq));
      stream(req, res);
      streamsOf(id).set(res, {});
      req.on('close', () => streamsOf(id).delete(res));
      tellTurn(id, records, [res]);
    } else if (api === '/v1/agent/changes')
      stream(
        req,
        res,
        state.changesLive
          ? frame('hello', { live: true, quiet_ms: state.changesQuietMs })
          : undefined,
        changeStreams,
      );
    else if (/^\/v1\/agent\/threads\/[^/]+\/questions$/.test(api) && req.method === 'GET')
      json(res, { questions: [] });
    else if (/^\/v1\/agent\/threads\/[^/]+\/side-chats$/.test(api) && req.method === 'GET')
      json(res, { side_chats: [] });
    else if (/\/stream$/.test(api)) stream(req, res);
    else if (READ_AHEAD.has(api) && req.method === 'GET')
      json(res, { detail: 'Not part of this fixture' }, 404);
    else {
      state.unknown.push(`${req.method} ${api}`);
      json(res, { detail: `Unimplemented browser fixture: ${api}` }, 501);
    }
    return true;
  }
  return { handle, close };
}
