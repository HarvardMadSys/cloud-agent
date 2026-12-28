// Lets a CLI go on when its provider refuses something that the CLI asks for by itself, which
// it otherwise does at every message. OpenCode, Kilo and pi have no setting for any of it:
// - an answer longer than the model gives
// - the limit of an answer by its older name
// - a reasoning level beside tools. OpenCode and Kilo send one for a `gpt-5` name when nobody
//   chose a level, and some of those models take tools on Chat Completions only without it.
//   They still reason then (learn.microsoft.com/azure/foundry/openai/how-to/reasoning). A
//   level that was chosen stays, and so does its refusal.
//
// A request is changed only after the provider refused it, and the same model's later ones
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

type Change = { name?: "max_completion_tokens"; most?: number; noLevel?: true }

const LONGEST_ANSWER = [
  /\bmax_(?:completion_)?tokens is too large: \d+\. this model supports at most (\d+) completion tokens/,
  /\bmax_tokens: \d+ > (\d+), which is the maximum allowed number of output tokens/,
  /\brange of max_(?:completion_)?tokens (?:is|should be) \[1,\s*(\d+)\]/,
  /\bmax_(?:completion_)?tokens must be less than or equal to (\d+), the maximum value/,
]
const OTHER_NAME =
  /\bmax_tokens is not supported with this model\. use max_completion_tokens instead/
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
    if (levelIsTheClis && body.reasoning_effort && NO_LEVEL_WITH_TOOLS.test(text)) {
      return { noLevel: true }
    }
    for (const sentence of LONGEST_ANSWER) {
      const most = Number(sentence.exec(text)?.[1])
      if (most > 0 && most < (body.max_completion_tokens ?? body.max_tokens)) return { most }
    }
  }
}

function changed(whole: any, { name, most, noLevel }: Change): any {
  const { reasoning_effort, ...levelless } = whole
  const body = noLevel && whole.tools?.length ? levelless : whole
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
const send = globalThis.fetch

const fetchWithin = async (url: any, init?: any): Promise<Response> => {
  const body = requestOf(url, init)
  if (!body) return send(url, init)
  const model = `${url} ${body.model}`
  let change = proved.get(model)
  for (let repeats = 0; ; repeats++) {
    const sent = change ? changed(body, change) : body
    const response = await send(url, change ? { ...init, body: JSON.stringify(sent) } : init)
    if (response.ok && change) proved.set(model, change)
    if (![400, 413, 422].includes(response.status) || repeats === MOST_REPEATS) return response
    const next = changeFor(await response.clone().text().catch(() => ""), sent)
    if (!next) return response
    change = { ...change, ...next }
  }
}

globalThis.fetch = Object.assign(fetchWithin, send) as typeof fetch

/** pi takes a file without one for a broken extension. */
export default function (): void {}
