// Explicit HTTP contract fixtures, not a replacement for control-plane/DB tests.
// Unknown API calls fail visibly so new UI dependencies cannot silently pass.
const timestamp = '2026-10-17T00:00:00Z';
// The owner's one verified connection: the only source a turn can run on.
const connectionId = `mconn_${'f'.repeat(32)}`;
const connection = {
  id: connectionId,
  name: 'Fixture provider',
  models: ['fixture-model'],
  model_runtimes: { 'fixture-model': ['codex'] },
  // Beside each model and agent: the provider declared no levels, so Auto alone.
  model_efforts: {
    'fixture-model': { codex: { status: 'unknown', levels: [], reason: 'not_read' } },
  },
};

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
    attempt_telemetry: [],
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

/** A job's usage as `GET …/usage` returns it, with these runtime counts and model source. */
function usage(counts = {}, source = null) {
  return {
    runtime: {
      source: 'runtime',
      input_tokens: null,
      output_tokens: null,
      cache_read_tokens: null,
      cache_write_tokens: null,
      reasoning_tokens: null,
      normalized_input_tokens: null,
      ...counts,
    },
    external_provider: true,
    source,
    version: null,
  };
}
/** An SSE frame, as the control plane writes one. */
function frame(event, data, id) {
  return `${id === undefined ? '' : `id: ${id}\n`}event: ${event}\ndata: ${JSON.stringify(data)}\n\n`;
}
/** A conversation's turns, oldest first. */
function turnsOf(jobs, threadId) {
  return [...jobs.values()]
    .filter((item) => item.thread_id === threadId)
    .sort((a, b) => a.turn_no - b.turn_no);
}

export function createFixture() {
  let state;
  const held = new Map();
  const streams = new Set();
  // The open owner change streams, and each job's open event streams.
  const changeStreams = new Set();
  const jobStreams = new Map();
  function close() {
    for (const { res } of held.values()) res.destroy();
    held.clear();
    for (const res of streams) res.end();
    streams.clear();
    changeStreams.clear();
    jobStreams.clear();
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
      delayCreate: false,
      dropCreate: false,
      delayFork: false,
      // A follow-up's send, and the first conversation read of the turn it starts.
      delayMessage: false,
      delayThread: false,
      messages: [],
      // Each job's stored events, as `/thread/events` serves them; a spec sets them.
      threadEvents: {},
      // Each job's workspace changes, runtime token counts and model source; a spec sets them.
      changes: {},
      usage: {},
      usageSource: {},
      // Whether the owner's change stream says it is live, as a deployment
      // that pushes changes does; a spec sets it.
      changesLive: false,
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
  function jobStream(id) {
    if (!jobStreams.has(id)) jobStreams.set(id, new Set());
    return jobStreams.get(id);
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
      // `jobs` changes the named jobs' fields, such as a state of `running`,
      // and adds a named job it does not have, such as a conversation's later turn.
      const { jobs = {}, ...settings } = await body(req);
      Object.assign(state, settings);
      for (const [id, fields] of Object.entries(jobs)) {
        state.jobs.set(id, Object.assign(state.jobs.get(id) ?? job(id), fields));
      }
      json(res, {});
      return true;
    }
    // Later records: a job's events on its open streams (and stored for a
    // reload), and its usage on the owner's change streams.
    if (path === '/__fixture/emit') {
      const { job: id, events = [], usage: counts, source = null } = await body(req);
      state.threadEvents[id] = [...(state.threadEvents[id] ?? []), ...events];
      for (const res of jobStream(id)) {
        for (const event of events) res.write(frame(event.event_type, event, event.id));
      }
      if (counts) {
        state.usage[id] = counts;
        state.usageSource[id] = source;
        for (const res of changeStreams) {
          res.write(frame('usage', { id, usage: usage(counts, source) }));
        }
      }
      json(res, { streams: jobStream(id).size, changeStreams: changeStreams.size });
      return true;
    }
    if (path === '/__fixture/state') {
      json(res, {
        creates: state.creates,
        forks: state.forks,
        messages: state.messages,
        pending: [...held.keys()],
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
    // The liveness check the page asks while reads go unanswered (`serverReach.ts`).
    if (api === '/healthz') json(res, { status: 'ok' });
    else if (api === '/v1/session/me')
      json(res, {
        id: 'browser-owner',
        agent_access: { allowed: true, permissions: ['agent.use'] },
      });
    else if (api === '/v1/agent/config')
      // All of it: the control plane always sends every field.
      json(res, {
        environment_limits: {},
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
          max_thread_files: 200,
          max_thread_bytes: 60 * 1024 * 1024,
        },
        repos: ['fixture/repository'],
        runtimes: ['codex'],
        mcp_runtimes: ['codex'],
        plugin_runtimes: [],
        runtime_reasoning_efforts: {},
        mcp_connections: [],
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
        github_connected: true,
        github_install_url: null,
        github_load_status: 'ready',
      });
    else if (api === '/v1/auth/account/locale' && req.method === 'PUT')
      // A local account's language: keep whatever the page chose.
      json(res, { locale: null, chosen_at: null });
    else if (api === '/v1/agent/branches')
      json(res, { branches: ['main'], default_branch: 'main' });
    else if (api === '/v1/agent/profile')
      json(res, {
        email: 'browser@example.invalid',
        first_name: 'Browser',
        last_name: '',
        image_data_url: null,
        companion_data_url: null,
        revision: 1,
      });
    else if (api === '/v1/agent/insights')
      json(res, { avatar: null, focus_areas: [], suggestions: [] });
    else if (api === '/v1/agent/queue-status')
      json(res, { stalled: null, at_running_turn_cap: false });
    else if (api === '/admin/agent/queue-status')
      json(res, { alarm: '', queue: {}, checked_at: new Date().toISOString() });
    else if (api === '/v1/agent/skills') json(res, { skills: [] });
    else if (api === '/v1/agent/ssh-servers') json(res, { servers: [] });
    else if (api === '/v1/agent/subscription-logins') json(res, { kept: [] });
    else if (api === '/v1/agent/mcp/connections') json(res, { connections: [] });
    else if (api === '/v1/agent/mcp/invocations')
      json(res, { invocations: [], has_more: false, next_before_id: null });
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
            // Opaque to the page; they change when the project's tasks do.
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
          last_activity_at: timestamp,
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
          // Start a response, then close before the advertised body arrives.
          // Destroying a reused socket before headers can make Chromium resend
          // the POST automatically, hiding the ambiguous response from the UI.
          res.writeHead(201, {
            'Content-Type': 'application/json',
            'Content-Length': '1024',
            Connection: 'close',
          });
          res.end('{');
        } else json(res, value, 201);
      }
    } else if (/^\/v1\/agent\/jobs\/[^/]+\/fork$/.test(api) && req.method === 'POST') {
      // As the control plane answers: the new conversation's copy of the
      // turn, named after its source, sharing the source's workspace.
      const source = state.jobs.get(api.split('/')[4]);
      const value = {
        ...job(`fork-${state.forks.length + 1}`, source.task_prompt),
        title: `${source.title} (fork)`,
        turn_no: source.turn_no,
        forked_from_job_id: source.id,
        fork_anchor_job_id: source.id,
      };
      state.jobs.set(value.id, value);
      state.forks.push(value.id);
      if (state.delayFork) held.set('fork', { res, value });
      else json(res, value, 201);
    } else if (/^\/v1\/agent\/jobs\/[^/]+$/.test(api)) {
      const value = state.jobs.get(api.split('/').at(-1));
      json(res, value ?? { detail: 'Unknown job' }, value ? 200 : 404);
    } else if (/^\/v1\/agent\/threads\/[^/]+\/messages$/.test(api) && req.method === 'POST') {
      // A follow-up on an idle conversation: the next turn, waiting for a host.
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
      // A turn no host has taken has no workspace to ask yet.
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
        patch: '',
        commits: [],
      });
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
    } else if (/\/thread\/events$/.test(api)) {
      const after = Number(url.searchParams.get('after') ?? 0);
      const events = (state.threadEvents[api.split('/')[4]] ?? []).filter(
        (event) => event.id > after,
      );
      json(res, { events, next_cursor: events.at(-1)?.id ?? after });
    } else if (/\/thread\/environment$/.test(api))
      // A bound workspace's environment, as the API answers it: with the
      // binding's id, and its preparation steps, a list empty until they run.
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
    // The Context tab asks for this as soon as it opens. A spec that shows the
    // tab's contents answers it itself; one that only passes through the tab
    // may leave before or after the request, and must not differ by which.
    else if (/\/thread\/context$/.test(api)) json(res, { detail: 'No context' }, 404);
    // Asked for once a turn's stored events name an attempt.
    else if (/\/attempts\/\d+\/telemetry$/.test(api)) json(res, { detail: 'No telemetry' }, 404);
    else if (/\/terminals$/.test(api) && req.method === 'GET')
      json(res, { terminals: state.terminals, max_sessions: 4 });
    // A terminal and its stream in one request: the terminal first, as the
    // stream's `session` event.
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
    else if (/\/terminals\/[^/]+\/stream$/.test(api)) {
      state.terminalStreams += 1;
      stream(req, res);
    } else if (/^\/v1\/agent\/jobs\/[^/]+\/stream$/.test(api))
      stream(req, res, undefined, jobStream(api.split('/')[4]));
    else if (api === '/v1/agent/changes')
      stream(
        req,
        res,
        state.changesLive ? frame('hello', { live: true }) : undefined,
        changeStreams,
      );
    // A running conversation is asked for the questions its agent is waiting on.
    else if (/^\/v1\/agent\/threads\/[^/]+\/questions$/.test(api) && req.method === 'GET')
      json(res, { questions: [] });
    else if (/\/stream$/.test(api)) stream(req, res);
    else {
      state.unknown.push(`${req.method} ${api}`);
      json(res, { detail: `Unimplemented browser fixture: ${api}` }, 501);
    }
    return true;
  }
  return { handle, close };
}
