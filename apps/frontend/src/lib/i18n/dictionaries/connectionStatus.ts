export const connectionStatusEn = {
  'connections.timedOut': 'Verification took too long. Nothing was saved; try again later.',
  'connections.reason.supported': 'Streaming and a tool call round trip both worked.',
  'connections.reason.blocked_address':
    'That address cannot be used: it resolves to a private, reserved or protected address, or has no public IPv4 address a sandbox can reach.',
  'connections.reason.unreachable': 'The provider could not be reached, or did not answer in time.',
  'connections.reason.too_slow':
    'The provider was too slow for this check to finish in time. Try again later.',
  'connections.reason.tls': 'The provider’s TLS certificate could not be verified.',
  'connections.reason.redirected':
    'The provider redirected the request. Enter the final Base URL instead.',
  'connections.reason.auth': 'The provider refused the API key (401/403).',
  'connections.reason.rate_limited':
    'The provider is rate limiting this key (429). Try again later.',
  'connections.reason.upstream_error': 'The provider failed to answer (5xx). Try again later.',
  'connections.reason.too_large': 'The provider’s answer was larger than a check reads.',
  'connections.reason.endpoint_missing':
    'The provider has no such endpoint or model (404). Check the Base URL and model ID.',
  'connections.reason.request_rejected':
    'The provider rejected a streaming request with a tool (400/422). The model may not support tool calls.',
  'connections.reason.tools_need_responses':
    'The provider does not take tools for this model on Chat Completions while it reasons. Agents that use the Responses API, such as Codex, can work with it.',
  'connections.reason.not_streaming': 'The provider did not answer with a stream.',
  'connections.reason.no_tool_call': 'The model did not call the offered tool exactly once.',
  'connections.reason.missing_call_id':
    'The model’s tool call carried no call id to answer it with.',
  'connections.reason.wrong_tool_arguments':
    'The model called the tool, but not with the value it was asked for.',
  'connections.reason.no_final_answer':
    'The model’s answer after the tool result did not repeat that result.',
  'connections.reason.stream_error':
    'The provider reported an error, or cut the answer short, inside the stream.',
  'connections.reason.incomplete_stream': 'The provider’s stream ended before the answer finished.',
  'connections.reason.unexpected_status': 'The provider answered with an unexpected HTTP status.',
  'connections.reason.invalid_response':
    'The provider’s answer could not be read in the expected format.',
  'connections.error': 'The request failed. Check the connection details and try again.',
  'connections.changedSince':
    'The connection has changed since, so nothing was done. Check it, then try again.',
  'connections.modelTaken':
    '{model} is already on your connection {name}. A model can be on only one of your connections; remove it there first.',
  'connections.notWith': 'Not with {agents}: {checks}',
  'connections.checkFailed': '{api} check: {reason}',
  'connections.kept.listTitle': 'New models',
  'connections.kept.settings': 'Open Settings → Models',
  'connections.kept.new': 'New',
  'connections.kept.title': 'Also available on {name}',
  'connections.kept.full':
    'This connection lists as many models as it can. Remove one to add another.',
  'connections.kept.add': 'Add {model}',
  'connections.kept.adding': 'Adding {model}…',
  'connections.kept.addShort': 'Add',
  'connections.kept.addingShort': 'Adding…',
  'connections.kept.verifying': 'Checking {model} with your key. This can take a minute.',
  'connections.kept.unusable': '{model} could not be verified for any agent, so it was not added.',
  'connections.kept.limited':
    'Too many verifications in the last hour. Nothing was added; try again later.',
  'connections.kept.failed': 'Could not add {model}. Nothing was changed; try again later.',
};
