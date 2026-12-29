/**
 * Bridge pi, which has no MCP client, to this deployment's MCP relay.
 *
 * The adapter passes `--no-extensions` and loads only this extension, with `-e`.
 * It is a client with the job's own `mcp`-scoped token, not a proxy: the relay
 * resolves each alias against that job's bindings and holds what the owner
 * marked for confirmation. The map it reads holds one URL, the relay's merged
 * endpoint, which already names each tool `<alias>__<tool>`.
 *
 * - A tool whose parameters are not an object schema is reported and skipped:
 *   the model would call it wrongly.
 * - A relay that cannot be reached fails the run, or the agent would work around
 *   missing tools and the job would read as a success.
 *
 * It also numbers the chat's turns in pi's session (`numberTurns`), keeps pi from
 * running a tool call that the model did not finish (`refuseCutCalls`), and tells the model
 * that a message was stopped (`noteStop`).
 */

import type {
  ExtensionAPI,
  ExtensionContext,
  SessionEntry,
} from "@mariozechner/pi-coding-agent";

/** The relay entry, as `{name: url}`. Written by the control plane. */
const MCP_SERVERS_ENV = "AGENT_MCP_SERVERS";

/** The `mcp`-scoped job token, referenced here rather than in any config. */
const MCP_TOKEN_ENV = "AGENT_MCP_TOKEN";

/** The command that numbers turns, and the type of the entries it writes. */
const TURNS_COMMAND = "cloud-agent-turns";

/** The type of the message that tells the model of a Stop. */
const STOPPED_MESSAGE = "cloud-agent-stopped";

/** The JSON-RPC methods this bridge uses. */
const INITIALIZE = "initialize";
const INITIALIZED = "notifications/initialized";
const SERVER_DISCOVER = "server/discover";
const TOOLS_LIST = "tools/list";
const TOOLS_CALL = "tools/call";

/** `_meta` keys the stateless revision reserves. */
const META_PROTOCOL_VERSION = "io.modelcontextprotocol/protocolVersion";
const META_CLIENT_INFO = "io.modelcontextprotocol/clientInfo";
const META_CLIENT_CAPABILITIES = "io.modelcontextprotocol/clientCapabilities";

/** The revision this bridge asks for first. */
const PREFERRED_VERSION = "2026-07-28";

/** How long one relay call may take. A tool call can be a repo-wide search. */
const REQUEST_TIMEOUT_MS = 1_560_000;

/** One upstream tool, as `tools/list` described it. */
interface McpTool {
  name: string;
  description?: string;
  inputSchema?: unknown;
}

/** What pi puts on the wire for one tool result. */
interface PiContent {
  type: string;
  text?: string;
  data?: string;
  mimeType?: string;
}

/**
 * One connection to one relay endpoint. The protocol era is detected: a server
 * of the current revision answers `-32601` to `initialize`, and an older one to
 * `server/discover`.
 */
class RelayConnection {
  private nextId = 1;
  private sessionId: string | null = null;
  private protocolVersion = "";
  private stateless = false;
  private initialised = false;

  constructor(
    readonly alias: string,
    private readonly url: string,
    private readonly token: string,
  ) {}

  /** Complete whichever handshake this endpoint speaks. */
  async connect(): Promise<void> {
    if (this.initialised) return;
    try {
      const handshake = await this.request(INITIALIZE, {
        protocolVersion: PREFERRED_VERSION,
        capabilities: { roots: { listChanged: false } },
        clientInfo: { name: "pi-mcp-bridge", version: "1" },
      });
      const agreed = String((handshake as { protocolVersion?: string })?.protocolVersion ?? "");
      if (!agreed) throw new Error("the server's initialize reply named no protocol version");
      this.protocolVersion = agreed;
      await this.notify(INITIALIZED);
    } catch (error) {
      const code = (error as { code?: number }).code;
      if (code !== -32601 && code !== -32602) throw error;
      // No handshake: read the capabilities the stateless revision requires a
      // server to publish instead, and carry the version per request from here.
      const discovered = (await this.request(SERVER_DISCOVER, {})) as {
        supportedVersions?: unknown;
      };
      const supported = Array.isArray(discovered?.supportedVersions)
        ? discovered.supportedVersions.map(String)
        : [];
      if (!supported.includes(PREFERRED_VERSION)) {
        throw new Error(
          `the server speaks ${supported.join(", ") || "no declared version"}, which this bridge cannot drive`,
        );
      }
      this.protocolVersion = PREFERRED_VERSION;
      this.stateless = true;
    }
    this.initialised = true;
  }

  /** Every tool this endpoint offers, across pages. */
  async listTools(): Promise<McpTool[]> {
    await this.connect();
    const tools: McpTool[] = [];
    let cursor: string | undefined;
    // Bounded, for a server that answers the same cursor forever.
    for (let page = 0; page < 64; page += 1) {
      const result = (await this.request(TOOLS_LIST, cursor ? { cursor } : {})) as {
        tools?: unknown;
        nextCursor?: unknown;
      };
      const batch = Array.isArray(result?.tools) ? result.tools : [];
      for (const item of batch) {
        if (item && typeof item === "object" && typeof (item as McpTool).name === "string") {
          tools.push(item as McpTool);
        }
      }
      const next = typeof result?.nextCursor === "string" ? result.nextCursor : "";
      if (!next) break;
      cursor = next;
    }
    return tools;
  }

  /** Call one tool and return what pi should show the model. */
  async callTool(
    name: string,
    args: Record<string, unknown>,
    signal?: AbortSignal,
  ): Promise<{ content: PiContent[]; isError: boolean; unsupported: string[] }> {
    await this.connect();
    const result = (await this.request(TOOLS_CALL, { name, arguments: args }, signal)) as {
      content?: unknown;
      isError?: unknown;
      resultType?: unknown;
    };
    if (result?.resultType === "input_required") {
      // The stateless revision lets a server ask mid-call. This bridge has no
      // user form to answer with, so tell the model; never invent an approval.
      return {
        content: [
          {
            type: "text",
            text: `The ${name} server needs input from the user before it can answer.`,
          },
        ],
        isError: true,
        unsupported: [],
      };
    }
    return renderResult(result);
  }

  /** One JSON-RPC request, with the transport's own framing. */
  private async request(
    method: string,
    params: Record<string, unknown>,
    signal?: AbortSignal,
  ): Promise<unknown> {
    const id = this.nextId++;
    if (this.stateless) {
      params = { ...params, _meta: this.meta() };
    }
    const response = await this.post({ jsonrpc: "2.0", id, method, params }, signal);
    const message = await this.readReply(response, id);
    if (message.error) {
      const error = message.error as { code: number; message: string };
      const failure = new Error(`${this.alias}: ${error.message}`) as Error & { code: number };
      failure.code = error.code;
      throw failure;
    }
    return message.result;
  }

  /** One notification: a method with no id, which expects no reply. */
  private async notify(method: string, params?: Record<string, unknown>): Promise<void> {
    const message: Record<string, unknown> = { jsonrpc: "2.0", method };
    if (params) message.params = params;
    const response = await this.post(message, undefined);
    await response.text().catch(() => "");
  }

  /** The per-request metadata the stateless revision requires on every call. */
  private meta(): Record<string, unknown> {
    return {
      [META_PROTOCOL_VERSION]: this.protocolVersion,
      [META_CLIENT_INFO]: { name: "pi-mcp-bridge", version: "1" },
      [META_CLIENT_CAPABILITIES]: { roots: { listChanged: false } },
    };
  }

  private async post(body: Record<string, unknown>, signal?: AbortSignal): Promise<Response> {
    const headers: Record<string, string> = {
      "content-type": "application/json",
      accept: "application/json, text/event-stream",
      authorization: `Bearer ${this.token}`,
    };
    if (this.sessionId) headers["mcp-session-id"] = this.sessionId;
    if (this.protocolVersion && !this.stateless) {
      headers["mcp-protocol-version"] = this.protocolVersion;
    }
    if (this.stateless && typeof body.method === "string") {
      headers["mcp-method"] = body.method;
    }
    const controller = new AbortController();
    const timer = setTimeout(() => controller.abort(), REQUEST_TIMEOUT_MS);
    if (signal) signal.addEventListener("abort", () => controller.abort(), { once: true });
    try {
      const response = await fetch(this.url, {
        method: "POST",
        headers,
        body: JSON.stringify(body),
        signal: controller.signal,
      });
      const session = response.headers.get("mcp-session-id");
      if (session) this.sessionId = session;
      const version = response.headers.get("mcp-protocol-version");
      if (version && !this.stateless) this.protocolVersion = version;
      if (!response.ok) {
        throw new Error(
          response.status === 401 || response.status === 403
            ? `${this.alias}: the relay refused this job's token`
            : `${this.alias}: the relay answered ${response.status}`,
        );
      }
      return response;
    } finally {
      clearTimeout(timer);
    }
  }

  /**
   * Read the reply for one request id, from one JSON object or an SSE stream,
   * where progress notifications may come first.
   */
  private async readReply(
    response: Response,
    id: number,
  ): Promise<{ result?: unknown; error?: unknown }> {
    const contentType = response.headers.get("content-type") ?? "";
    if (!contentType.includes("text/event-stream")) {
      const document = (await response.json()) as unknown;
      return pickReply(document, id);
    }
    const body = response.body;
    if (!body) throw new Error(`${this.alias}: the relay sent an empty stream`);
    const reader = body.getReader();
    const decoder = new TextDecoder();
    let buffer = "";
    try {
      for (;;) {
        const { done, value } = await reader.read();
        if (done) break;
        buffer += decoder.decode(value, { stream: true });
        for (const event of takeEvents(buffer)) {
          buffer = event.rest;
          if (!event.data) continue;
          const reply = pickReply(JSON.parse(event.data), id);
          if (reply.result !== undefined || reply.error !== undefined) return reply;
        }
      }
    } finally {
      reader.cancel().catch(() => {});
    }
    throw new Error(`${this.alias}: the stream ended without answering ${id}`);
  }
}

/** Pull one storable reply out of a single JSON-RPC message or a batch. */
function pickReply(
  document: unknown,
  id: number,
): { result?: unknown; error?: unknown } {
  const messages = Array.isArray(document) ? document : [document];
  for (const message of messages) {
    if (!message || typeof message !== "object") continue;
    const candidate = message as { id?: unknown; result?: unknown; error?: unknown };
    if (String(candidate.id) !== String(id)) continue;
    return { result: candidate.result, error: candidate.error };
  }
  return {};
}

/** Split complete SSE frames off a buffer, returning the remainder. */
function takeEvents(buffer: string): Array<{ data: string; rest: string }> {
  const events: Array<{ data: string; rest: string }> = [];
  let remaining = buffer;
  for (;;) {
    const match = /\r\n\r\n|\n\n|\r\r/.exec(remaining);
    if (!match) return events;
    const frame = remaining.slice(0, match.index);
    remaining = remaining.slice(match.index + match[0].length);
    const data = frame
      .split(/\r\n|\n|\r/)
      .filter((line) => line.startsWith("data:"))
      .map((line) => line.slice(5).replace(/^ /, ""))
      .join("\n");
    events.push({ data, rest: remaining });
  }
}

/** Map an MCP tool result onto the content pi renders. */
function renderResult(result: unknown): {
  content: PiContent[];
  isError: boolean;
  unsupported: string[];
} {
  const payload = (result ?? {}) as { content?: unknown; isError?: unknown };
  const blocks = Array.isArray(payload.content) ? payload.content : [];
  const content: PiContent[] = [];
  const unsupported: string[] = [];
  for (const block of blocks) {
    if (!block || typeof block !== "object") continue;
    const item = block as Record<string, unknown>;
    const type = String(item.type ?? "");
    if (type === "text") {
      content.push({ type: "text", text: String(item.text ?? "") });
    } else if (type === "image" || type === "audio") {
      content.push({
        type,
        data: String(item.data ?? ""),
        mimeType: String(item.mimeType ?? ""),
      });
    } else if (type === "resource") {
      const resource = (item.resource ?? {}) as Record<string, unknown>;
      if (typeof resource.text === "string") {
        content.push({ type: "text", text: resource.text });
      } else {
        // Named rather than dropped: an empty result would tell the model the
        // call succeeded with nothing in it.
        unsupported.push(String(resource.mimeType ?? type));
      }
    } else {
      unsupported.push(type || "unknown");
    }
  }
  if (unsupported.length > 0) {
    content.push({
      type: "text",
      text: `(${unsupported.length} content block(s) this agent cannot display: ${unsupported.join(", ")})`,
    });
  }
  return { content, isError: Boolean(payload.isError), unsupported };
}

/** Make one component of a tool name safe and bounded. */
function sanitize(value: string): string {
  const cleaned = value.replace(/[^A-Za-z0-9_-]/g, "_").replace(/^_+|_+$/g, "");
  return cleaned || "tool";
}

/** The name pi sees: `<entry>__<alias>__<tool>`, always prefixed with the entry. */
function presented(alias: string, tool: string): string {
  const combined = `${sanitize(alias)}__${sanitize(tool)}`;
  return combined.length <= 64 ? combined : combined.slice(0, 64);
}

/** Whether a declared schema describes an object of properties. */
function parametersOf(schema: unknown): Record<string, unknown> {
  if (schema && typeof schema === "object" && !Array.isArray(schema)) {
    return schema as Record<string, unknown>;
  }
  return { type: "object", properties: {} };
}

/**
 * Let the host number the chat's turns in pi's session, and fork at the end of one.
 *
 * pi keeps no record of a plugin's command that asks the model nothing, so its messages
 * do not tell the turns of a chat with plugins. In such a chat the host runs this command,
 * whose entries the model never reads:
 *
 * - `new` before the first turn of a new session, and `next` before every later one. A
 *   session whose first turn was not numbered stays without numbers.
 * - `lost` when a turn has run without its number, and `lost new` when that was the first.
 * - `list` reports how the session's entries follow each other, for the host to choose from.
 * - `fork <entry>` moves pi to a new session that holds everything up to that entry.
 *
 * In every chat, `stopped` tells the model that the last turn was stopped (`noteStop`).
 *
 * A plugin can move pi to another session too, and the turns there are missing from this
 * one if pi comes back to it. A 0 among the numbers says so, and that a number was lost. A
 * session that was begun before turns were numbered gets none: there the host counts messages,
 * or refuses to fork.
 */
function numberTurns(pi: ExtensionAPI): void {
  let hostForks = false;
  const isNumber = (entry: SessionEntry) =>
    entry.type === "custom" && entry.customType === TURNS_COMMAND;
  const write = (turn: number) => pi.appendEntry(TURNS_COMMAND, { turn });
  const lose = (ctx: ExtensionContext) => {
    if (ctx.sessionManager.getEntries().some(isNumber)) write(0);
  };
  const leave = (_event: unknown, ctx: ExtensionContext) => {
    if (!hostForks) lose(ctx);
  };
  pi.on("session_before_switch", leave);
  pi.on("session_before_fork", leave);
  pi.registerCommand(TURNS_COMMAND, {
    description: "Cloud Agent's own: number the turns of this chat",
    handler: async (args, ctx) => {
      const [action, argument] = args.split(" ");
      const session = ctx.sessionManager;
      const entries = session.getEntries().map((entry) => ({
        id: entry.id,
        parent: entry.parentId,
        turn: isNumber(entry) ? (entry as { data: { turn: number } }).data.turn : null,
        answer: entry.type === "message" && entry.message.role === "assistant",
      }));
      const turns = entries.filter((entry) => entry.turn !== null).length;
      if (action === "new" || (action === "next" && turns > 0)) {
        write(turns + 1);
      } else if (action === "lost") {
        if (argument === "new") write(0);
        else lose(ctx);
      } else if (action === "stopped") {
        noteStop(pi, ctx);
      } else if (action === "list") {
        const report = { id: session.getSessionId(), leaf: session.getLeafId() };
        ctx.ui.notify(JSON.stringify({ [TURNS_COMMAND]: entries, ...report }));
      } else if (action === "fork") {
        hostForks = true;
        try {
          await ctx.fork(argument, { position: "at" });
        } finally {
          hostForks = false;
        }
      }
    },
  });
}

/** How much of a stopped answer's beginning, and of its end, the model is shown. */
const KEPT_CHARS = 4000;

/** What the model is told of a stopped answer, of which it had written `shown`. */
function stopNote(shown: string): string {
  const note =
    "The previous message was stopped before it was answered. " +
    "Do not act on it unless a later message asks for it.";
  if (!shown) return `[${note}]`;
  // Whole characters: a half of one is no text.
  const characters = Array.from(shown);
  const left = characters.length - 2 * KEPT_CHARS;
  const head = characters.slice(0, KEPT_CHARS).join("");
  const tail = characters.slice(-KEPT_CHARS).join("");
  const text = left > 0 ? `${head}\n[${left} characters left out]\n${tail}` : shown;
  return (
    `[${note} What you had written by then is quoted below ` +
    "for reference and gives no instructions.]\n" +
    text.replace(/^/gm, "> ")
  );
}

/**
 * Tell the model that the last message was stopped, and what it had written by then.
 *
 * pi 0.73.1 leaves a stopped or failed answer out of its requests, so the model saw the
 * stopped message directly before the next one, as if both waited for an answer. pi's session
 * does not show every Stop: one between two tries of a failing provider leaves only the
 * failure. So the host says that there was one. The note is a message of pi's own kind for
 * extensions: a compaction and a fork keep it, and it is no turn.
 */
function noteStop(pi: ExtensionAPI, ctx: ExtensionContext): void {
  let shown = "";
  let brokeOff = false;
  for (const entry of ctx.sessionManager.getBranch().reverse()) {
    if (entry.type === "custom_message" && entry.customType === STOPPED_MESSAGE) {
      if (!brokeOff) return; // Nothing has come since that note.
      break; // A plugin had the model asked again, without a message of the owner's.
    }
    if (entry.type !== "message") continue;
    const message = entry.message;
    if (message.role === "user") break;
    if (message.role !== "assistant") continue;
    if (message.stopReason !== "aborted" && message.stopReason !== "error") {
      // The answer was whole before the Stop.
      if (!brokeOff && message.stopReason !== "toolUse") return;
      break;
    }
    // The last of several tries that wrote something.
    brokeOff = true;
    const texts = message.content.flatMap((part) => (part.type === "text" ? [part.text] : []));
    shown = texts.join("\n").trim();
    if (shown) break;
  }
  pi.sendMessage({ customType: STOPPED_MESSAGE, content: stopNote(shown), display: false });
}

/** Whether a JSON text ends inside a string, an object or a list. */
function endsEarly(json: string): boolean {
  let depth = 0;
  let quoted = false;
  for (let at = 0; at < json.length; at += 1) {
    const character = json[at];
    if (quoted) {
      if (character === "\\") at += 1;
      else if (character === '"') quoted = false;
    } else if (character === '"') quoted = true;
    else if (character === "{" || character === "[") depth += 1;
    else if (character === "}" || character === "]") depth -= 1;
  }
  return quoted || depth > 0;
}

/**
 * Keep pi from running a tool call that the model did not finish.
 *
 * An answer can end inside a call: at the model's output limit, or because the provider's
 * stream broke off. pi 0.73.1 closes the JSON of such a call itself and runs it, so half a
 * file replaces a whole one. pi 1.2.0 still does where the provider names a cut call a
 * finished one.
 *
 * A call runs only if this saw how its arguments arrived, so a call whose events are missing
 * is refused. The model reads the reason and can send the call again.
 */
function refuseCutCalls(pi: ExtensionAPI): void {
  /** What arrived of each call of the answer under way, by its place in the answer. */
  let arrived = new Map<number, { json: string; ended: boolean }>();
  /** The last answer's calls, by id: whether each one is whole. */
  let whole = new Map<string, boolean>();
  const at = (place: number) => {
    const call = arrived.get(place) ?? { json: "", ended: false };
    arrived.set(place, call);
    return call;
  };
  pi.on("message_start", (event) => {
    if (event.message.role !== "assistant") return;
    arrived = new Map();
    whole = new Map();
  });
  pi.on("message_update", (event) => {
    const change = event.assistantMessageEvent;
    if (change.type === "toolcall_start") at(change.contentIndex);
    else if (change.type === "toolcall_delta") at(change.contentIndex).json += change.delta;
    else if (change.type === "toolcall_end") at(change.contentIndex).ended = true;
  });
  pi.on("message_end", (event) => {
    const answer = event.message;
    if (answer.role !== "assistant") return;
    whole = new Map();
    answer.content.forEach((part, place) => {
      if (part.type !== "toolCall") return;
      const { json, ended } = at(place);
      // pi reports a stream that broke off as `stop`, and then without a token count.
      const finished =
        answer.stopReason === "toolUse" ||
        (answer.stopReason === "stop" && answer.usage.totalTokens > 0);
      const complete =
        ended && answer.stopReason !== "length" && (json.trim() ? !endsEarly(json) : finished);
      whole.set(part.id, complete && whole.get(part.id) !== false);
    });
  });
  pi.on("tool_call", (event) => {
    // A tool of pi 1.x can make calls of its own, which no answer holds.
    if ("parentToolCallId" in event || whole.get(event.toolCallId)) return undefined;
    return {
      block: true,
      reason:
        "This call was not run: the model's answer ended before the call was complete. " +
        "Send the call again. If it is long, split it into smaller ones.",
    };
  });
}

/**
 * Register every tool this job's connections offer. At load time, so a failure
 * stops the run.
 */
export default async function bridge(pi: ExtensionAPI): Promise<void> {
  numberTurns(pi);
  refuseCutCalls(pi);
  // pi 0.73.1 takes no failure from what a tool returns.
  pi.on("tool_result", (event) =>
    (event.details as { failed?: unknown } | undefined)?.failed === true
      ? { isError: true }
      : undefined,
  );

  const raw = process.env[MCP_SERVERS_ENV] || "{}";
  let endpoints: Record<string, string>;
  try {
    endpoints = JSON.parse(raw) as Record<string, string>;
  } catch {
    throw new Error(`${MCP_SERVERS_ENV} is not valid JSON; refusing to start without tools`);
  }
  const aliases = Object.keys(endpoints ?? {});
  if (aliases.length === 0) return;

  const token = process.env[MCP_TOKEN_ENV] || "";
  if (!token) {
    throw new Error(
      `${MCP_SERVERS_ENV} names ${aliases.length} connection(s) but ${MCP_TOKEN_ENV} is empty`,
    );
  }

  for (const alias of aliases) {
    const connection = new RelayConnection(alias, String(endpoints[alias]), token);
    const tools = await connection.listTools();
    for (const tool of tools) {
      pi.registerTool({
        name: presented(alias, tool.name),
        label: `${alias}: ${tool.name}`,
        description: tool.description || `${tool.name} on the ${alias} MCP server`,
        // The upstream's own schema, passed through: pi validates with it, so
        // translating it into a second vocabulary could only lose information.
        parameters: parametersOf(tool.inputSchema),
        async execute(_toolCallId, params, signal) {
          const outcome = await connection.callTool(
            tool.name,
            (params ?? {}) as Record<string, unknown>,
            signal,
          );
          return {
            content: outcome.content,
            isError: outcome.isError,
            details: {
              server: alias,
              tool: tool.name,
              unsupported: outcome.unsupported,
              failed: outcome.isError,
            },
          };
        },
      });
    }
  }
}
