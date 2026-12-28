// Lets a CLI go on when its provider refuses something that the CLI asks for by itself, which
// it otherwise does at every message. OpenCode, Kilo and pi have no setting for any of it:
// - an answer longer than the model gives
// - the limit of an answer by its older name
// - a reasoning level beside tools. OpenCode and Kilo send one for a `gpt-5` name when nobody
//   chose a level, and some of those models take tools on Chat Completions only without it.
//   They still reason then (learn.microsoft.com/azure/foundry/openai/how-to/reasoning). A
//   level that was chosen stays, and so does its refusal.
//
// It also gives Google back the signature that came with a tool call, which all three leave
// out. Gemini 3 and later refuse the call's result without it
// (ai.google.dev/gemini-api/docs/thought-signatures).
//
// Otherwise a request is changed only after the provider refused it, and the same model's later ones
// once an answer has proved the change. The wordings are those of `refusals.py` in
// `cloud_agent_shared/protocol_compat`, which does this for Claude Code.
//
// OpenCode and Kilo have the Bun runtime load this ahead of the CLI, by the variable
// `BUN_INSPECT_PRELOAD`. pi loads it as an extension. Their wrappers see to both.
const { BUN_INSPECT_PRELOAD, OPENCODE_GATEWAY_REASONING_EFFORT, KILO_GATEWAY_REASONING_EFFORT } =
  process.env
/** pi sends a level only when one was chosen. */
const levelIsTheClis =
  !!BUN_INSPECT_PRELOAD && !OPENCODE_GATEWAY_REASONING_EFFORT && !KILO_GATEWAY_REASONING_EFFORT
delete process.env.BUN_INSPECT_PRELOAD // or the agent's own Bun programs would load it too

type Change = { name?: "max_completion_tokens"; most?: number; noLevel?: true; unsigned?: true }

const LONGEST_ANSWER = [
  /\bmax_(?:completion_)?tokens is too large: \d+\. this model supports at most (\d+) completion tokens/,
  /\bmax_tokens: \d+ > (\d+), which is the maximum allowed number of output tokens/,
  /\brange of max_(?:completion_)?tokens (?:is|should be) \[1,\s*(\d+)\]/,
  /\bmax_(?:completion_)?tokens must be less than or equal to (\d+), the maximum value/,
]
const OTHER_NAME =
  /\bmax_tokens is not supported with this model\. use max_completion_tokens instead/
const UNSIGNED = /\bmissing a thought_signature\b/
/** What Google takes for a call whose signature is lost. */
const NO_SIGNATURE = { google: { thought_signature: "skip_thought_signature_validator" } }
const NO_LEVEL_WITH_TOOLS = /\bfunction tools with reasoning_effort are not supported\b/

/** A validation error repeats the request, and so what the conversation says. */
const ECHO = /^\s*(?:\[\s*\{|\d+ validation errors?\b)/
/** One request is sent again at most this often: a name, a level and a shorter limit. */
const MOST_REPEATS = 3

function parsed(text: string): any {
  try {
    return JSON.parse(text)
  } catch {
    return
  }
}

/** The provider's own words in an error answer, a gateway's nested ones included. */
function wordsOf(answer: any): string[] {
  const first = Array.isArray(answer) ? answer[0] : answer
  if (!first || typeof first !== "object") return []
  const { error } = first
  const found = [first.message, first.detail, error, error?.message, error?.detail]
  const raw = error?.metadata?.raw // OpenRouter
  if (typeof raw === "string") found.push(...(parsed(raw) ? wordsOf(parsed(raw)) : [raw]))
  return found
    .filter((text) => typeof text === "string" && !ECHO.test(text))
    .map((text) => text.slice(0, 1000).replace(/[`'"]/g, "").toLowerCase())
}

/** What a refusal shows how to change, or nothing. */
function changeFor(refusal: string, body: any): Change | undefined {
  for (const text of wordsOf(parsed(refusal))) {
    if (body.max_tokens != null && OTHER_NAME.test(text)) return { name: "max_completion_tokens" }
    if (UNSIGNED.test(text)) return { unsigned: true }
    if (levelIsTheClis && body.reasoning_effort && NO_LEVEL_WITH_TOOLS.test(text)) {
      return { noLevel: true }
    }
    for (const sentence of LONGEST_ANSWER) {
      const most = Number(sentence.exec(text)?.[1])
      if (most > 0 && most < (body.max_completion_tokens ?? body.max_tokens)) return { most }
    }
  }
}

/** The same value as text, whatever the order of its keys: a CLI writes the arguments anew. */
function sorted(value: any): any {
  if (Array.isArray(value)) return value.map(sorted)
  if (!value || typeof value !== "object") return value
  return Object.keys(value).sort().map((key) => [key, sorted(value[key])])
}

/** Some providers use an id again, so a call is known by its arguments too. */
function keyOf(id: unknown, written: unknown): string {
  const text = String(written || "{}")
  const value = parsed(text)
  return `${id}\n${value === undefined ? text : JSON.stringify(sorted(value))}`
}

function keep(id: string, written: string, extra: object): void {
  signatures.set(keyOf(id, written), extra)
  if (signatures.size > MOST_SIGNATURES) signatures.delete(signatures.keys().next().value!)
}

/** The body with the first call of each answer signed; the same body when there is nothing to add. */
function signed(body: any, unknown?: object): any {
  let added = false
  const messages = body.messages?.map?.((message: any) => {
    const [first, ...others] = message?.tool_calls ?? []
    const extra_content = first?.extra_content ? undefined : (signatures.get(keyOf(first?.id, first?.function?.arguments)) ?? unknown)
    if (!first || !extra_content) return message
    added = true
    return { ...message, tool_calls: [{ ...first, extra_content }, ...others] }
  })
  return added ? { ...body, messages } : body
}

/** Remembers what a streamed answer sends with its tool calls. */
function reading(response: Response): Response {
  if (!response.body) return response
  const decoder = new TextDecoder()
  const calls: { index: unknown; id: string; written: string; extra?: object }[] = []
  let rest = ""
  const readLine = (line: string) => {
    if (!line.startsWith("data:") || !/"tool_calls"|"finish_reason"/.test(line)) return
    const choice = parsed(line.slice(5))?.choices?.[0]
    for (const { index, id, function: named, extra_content } of choice?.delta?.tool_calls ?? []) {
      let call = calls.findLast((one) => one.index === index && (!id || one.id === id))
      if (!call) calls.push((call = { index, id, written: "" }))
      call.written += named?.arguments ?? ""
      call.extra = extra_content ?? call.extra
    }
    // The CLI may ask again before the stream has ended.
    if (!choice?.finish_reason) return
    for (const { id, written, extra } of calls) if (id && extra) keep(id, written, extra)
  }
  const read = new TransformStream<Uint8Array, Uint8Array>({
    transform(chunk, controller) {
      controller.enqueue(chunk)
      const lines = (rest + decoder.decode(chunk, { stream: true })).split("\n")
      rest = lines.pop() ?? ""
      lines.forEach(readLine)
    },
  })
  const { status, statusText, headers } = response
  return new Response(response.body.pipeThrough(read), { status, statusText, headers })
}

function changed(whole: any, { name, most, noLevel, unsigned }: Change): any {
  const { reasoning_effort, ...levelless } = whole
  const kept = noLevel && whole.tools?.length ? levelless : whole
  const body = unsigned ? signed(kept, NO_SIGNATURE) : kept
  const { max_tokens, max_completion_tokens, ...rest } = body
  const asked = max_completion_tokens ?? max_tokens
  if (asked == null) return body
  const field = name ?? (max_tokens == null ? "max_completion_tokens" : "max_tokens")
  return { ...rest, [field]: Math.min(asked, most ?? asked) }
}

function requestOf(url: unknown, init: any): any {
  if (typeof init?.body !== "string") return
  if (!/\/chat\/completions(?:\?|$)/.test(String(url))) return
  const body = parsed(init.body)
  return body && typeof body === "object" ? body : undefined
}

const proved = new Map<string, Change>()
const signatures = new Map<string, object>()
/** The oldest is forgotten first. */
const MOST_SIGNATURES = 10_000
const send = globalThis.fetch

const fetchWithin = async (url: any, init?: any): Promise<Response> => {
  const asked = requestOf(url, init)
  if (!asked) return send(url, init)
  const body = signed(asked)
  const model = `${url} ${body.model}`
  let change = proved.get(model)
  for (let repeats = 0; ; repeats++) {
    const sent = change ? changed(body, change) : body
    const same = sent === asked
    const response = await send(url, same ? init : { ...init, body: JSON.stringify(sent) })
    if (response.ok && change) proved.set(model, change)
    // Only Google signs calls, and no other model's answers need to pass through here.
    if (response.ok && /gemini/i.test(body.model)) return reading(response)
    if (![400, 413, 422].includes(response.status) || repeats === MOST_REPEATS) return response
    const next = changeFor(await response.clone().text().catch(() => ""), sent)
    if (!next) return response
    change = { ...change, ...next }
  }
}

globalThis.fetch = Object.assign(fetchWithin, send) as typeof fetch

/** pi takes a file without one for a broken extension. */
export default function (): void {}
