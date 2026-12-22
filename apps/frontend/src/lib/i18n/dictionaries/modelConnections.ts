export const modelConnectionsEn = {
  'connections.invalid': 'Check the highlighted fields, then try again.',
  'connections.invalid.name': 'Enter a connection name of up to 64 characters.',
  'connections.invalid.url':
    'Enter an HTTPS Base URL without a username, password, query or fragment.',
  'connections.invalid.key': 'Use a printable API key without spaces.',
  'connections.invalid.model': 'Use the exact model ID, without spaces (up to 200 characters).',
  'connections.timedOut': 'Verification took too long. Nothing was saved; try again later.',
  'connections.modelLimit': 'Up to {max} models per connection.',
  'connections.reason.supported': 'Streaming and a tool call round trip both worked.',
  'connections.reason.blocked_address':
    'That address cannot be used: it resolves to a private, reserved or protected address, or has no public IPv4 address a sandbox can reach.',
  'connections.reason.unreachable': 'The provider could not be reached, or did not answer in time.',
  'connections.reason.tls': "The provider's TLS certificate could not be verified.",
  'connections.reason.redirected':
    'The provider redirected the request. Enter the final Base URL instead.',
  'connections.reason.auth': 'The provider refused the API key (401/403).',
  'connections.reason.rate_limited':
    'The provider is rate limiting this key (429). Try again later.',
  'connections.reason.upstream_error': 'The provider failed to answer (5xx). Try again later.',
  'connections.reason.too_large': "The provider's answer was larger than a check reads.",
  'connections.reason.endpoint_missing':
    'The provider has no such endpoint or model (404). Check the Base URL and model ID.',
  'connections.reason.request_rejected':
    'The provider rejected a streaming request with a tool (400/422). The model may not support tool calls.',
  'connections.reason.not_streaming': 'The provider did not answer with a stream.',
  'connections.reason.no_tool_call': 'The model did not call the offered tool exactly once.',
  'connections.reason.missing_call_id':
    "The model's tool call carried no call id to answer it with.",
  'connections.reason.wrong_tool_arguments':
    'The model called the tool, but not with the value it was asked for.',
  'connections.reason.no_final_answer':
    "The model's answer after the tool result did not repeat that result.",
  'connections.reason.stream_error':
    'The provider reported an error, or cut the answer short, inside the stream.',
  'connections.reason.incomplete_stream': "The provider's stream ended before the answer finished.",
  'connections.reason.unexpected_status': 'The provider answered with an unexpected HTTP status.',
  'connections.reason.invalid_response':
    "The provider's answer could not be read in the expected format.",
  'connections.title': 'Personal model connections',
  'connections.description':
    'Run your tasks on your own provider’s API key. Connections are private to you, and your provider bills that key and sets its usage limits.',
  'connections.add': 'Add connection',
  'connections.empty': 'No personal connections yet.',
  'connections.unavailable': 'Personal model connections are not available on this deployment yet.',
  'connections.loadError': 'Could not load your connections.',
  'connections.error': 'The request failed. Check the connection details and try again.',
  'connections.name': 'Connection name',
  'connections.url': 'Base URL',
  'connections.key': 'API key',
  'connections.showKey': 'Show API key',
  'connections.hideKey': 'Hide API key',
  'connections.keyKept': 'Leave blank to keep the saved key',
  'connections.keyForChangedUrl': 'Enter the API key for the changed Base URL',
  'connections.secretHint':
    'The agent and the code it runs can read this key inside your sandbox. Use a dedicated key with limits set at your provider.',
  'connections.models': 'Model IDs',
  'connections.modelsHint':
    'Exactly as your provider names them. Press Enter to add another, up to {max}.',
  'connections.modelList': 'Models to save',
  'connections.anotherModel': 'Another model ID',
  'connections.addModel': 'Add',
  'connections.removeModel': 'Remove {model}',
  'connections.modelRefused': 'Not usable: {reason}',
  'connections.edit': 'Edit',
  'connections.save': 'Save',
  'connections.verifySave': 'Verify and save',
  'connections.verifying': 'Verifying with your provider… this can take up to four minutes.',
  'connections.verifyingShort': 'Verifying…',
  'connections.cancel': 'Cancel',
  'connections.busy': 'Working…',
  'connections.billing':
    'Verifying sends a few small requests to your provider for each model, which it may bill.',
  'connections.refused':
    'Not saved: a model could not be verified for any agent. Fix or remove it, then try again.',
  'connections.limited': 'Too many verifications in the last hour. Nothing was saved; try later.',
  'connections.changed':
    'The connection changed while this was being saved. Nothing was saved; try again.',
  'connections.nameTaken': 'You already have a connection with this name.',
  'connections.modelTaken':
    '{model} is already on your connection {name}. A model can be on only one of your connections; remove it there first.',
  'connections.enabled': 'Enabled',
  'connections.disabled': 'Disabled',
  'connections.enable': 'Enable',
  'connections.disable': 'Disable',
  'connections.delete': 'Delete',
  'connections.more': 'More actions for {name}',
  'connections.confirmDelete':
    'Delete {name}? Tasks using it will need another model connection. Keys your tasks already used stay encrypted with those workspaces’ history so their output can still be scanned for them. This does not revoke the key at your provider.',
  'connections.confirmDisable':
    'Disable {name}? Its running agent processes will stop and its queued runs cannot start until it is enabled.',
  'connections.confirm': 'Confirm',
  'connections.agents': 'Works with {agents}',
  'connections.notUsable': 'No agent can use this model. Edit the connection to fix it.',
  'connections.notWith': 'Not with {agents}: {checks}',
  'connections.checkFailed': '{api} check: {reason}',
  // A model's row in Settings → Models: which agents it works with, in a few
  // words, and under it one line for each agent.
  'connections.summary.all': 'All agents',
  'connections.summary.only': '{agents} only',
  'connections.summary.none': 'No agents',
  'connections.agentWorks': 'Works',
  'connections.agentUnavailable': 'Not available',
  'connections.modelDetails': 'Details for {model}',
  // What the composer offers each agent: Auto, then the provider's declared
  // levels that agent can send.
  'connections.effortLevels': 'Reasoning levels: {levels}',
  'connections.effortAgents': 'Reasoning levels with {agents}: {levels}',
  'connections.effortNone': 'The provider declares no reasoning levels; tasks run at Auto.',
  'connections.effortCannotSend':
    'No agent can send a reasoning level the provider declares; tasks run at Auto.',
  'connections.effortUnknown':
    'The provider does not say which reasoning levels it accepts; tasks run at Auto.',
  'connections.refreshEfforts': 'Refresh reasoning levels',
  'connections.refreshEffortsHint':
    "Reads the provider's model list again for the reasoning levels it declares. Uses one check; no model is run.",
  'connections.refreshEffortsFailed':
    'Could not refresh the reasoning levels. Nothing was changed; try again later.',
  'connections.refreshEffortsUnreadable':
    "Could not read the provider's model list. Nothing was changed; try again later.",
  'connections.refreshEffortsUnusable':
    "The provider's model list cannot be read at this Base URL. Nothing was changed; trying again will not help.",
  'connections.refreshEffortsKeyRefused':
    "The provider refused this connection's key. Nothing was changed; update the key to read the reasoning levels again.",
  'connections.refreshingEfforts': 'Refreshing…',
  'connections.refreshEffortsChanged': 'Reasoning levels updated from the provider.',
  'connections.refreshEffortsSame':
    'Checked again: the provider declares the same reasoning levels.',
  'connections.refreshEffortsKept':
    "One of the provider's model lists could not be read; what was last read from it was kept.",
  'connections.refreshEffortsChangedKept':
    'Reasoning levels updated from the provider. One of its model lists could not be read; what was last read from it was kept.',
  // A model's own check, run again with the saved key, for one whose checks
  // could not finish (a rate limit, a timeout, a 5xx, a broken stream).
  'connections.recheck': 'Re-check',
  'connections.recheckModel': 'Re-check {model}',
  'connections.rechecking': 'Re-checking…',
  'connections.recheckingModel': 'Re-checking {model}…',
  'connections.recheckHint':
    "Runs this model's checks again with the saved key. Uses one check; your provider may bill those few requests.",
  'connections.recheckDone':
    'Checked again. A check that still could not finish kept what it found before.',
  'connections.recheckUnusable':
    'The new check found no agent that can use this model, so nothing was changed. Edit the connection to fix it.',
  'connections.recheckLimited':
    'Too many checks in the last hour. Nothing was changed; try again later.',
  'connections.recheckChanged':
    'The connection changed while the model was being checked. Nothing was changed; try again.',
  'connections.recheckFailed':
    'Could not check the model again. Nothing was changed; try again later.',
  'connections.suggest.load': 'Load models from provider',
  'connections.suggest.loadingShort': 'Loading…',
  'connections.suggest.hint':
    'Optional. Uses one of your hourly checks. Nothing is saved; picked models are verified when you save.',
  'connections.suggest.needsDetails':
    'Enter the Base URL and API key to load your provider’s models.',
  'connections.suggest.needsKey': 'Enter the API key to load models from the changed Base URL.',
  'connections.suggest.needsUrl':
    'To load models, use an HTTPS Base URL without a username, password, query or fragment.',
  'connections.suggest.loading': 'Loading your provider’s models…',
  'connections.suggest.listed': 'Your provider lists {total}. Pick one to add, or type any ID.',
  'connections.suggest.narrow': 'Showing {shown} of {total}. Type above to narrow the list.',
  'connections.suggest.noMatch': 'No listed model matches. Press Enter to add what you typed.',
  'connections.suggest.allAdded': 'All listed models have been added. You can still type an ID.',
  'connections.suggest.empty': 'Your provider listed no models. Type the model ID instead.',
  'connections.suggest.list': 'Models your provider lists',
  'connections.suggest.pick': 'Add {model}',
  'connections.suggest.problem.unsupported':
    'Your provider doesn’t offer a model list. Type the model ID instead.',
  'connections.suggest.problem.auth':
    'Your provider refused this API key, so no list was loaded. Check the key, or type the model ID.',
  'connections.suggest.problem.unreachable':
    'Couldn’t reach your provider at this Base URL. Check it, or type the model ID.',
  'connections.suggest.problem.rateLimited':
    'Your provider is rate limiting this key. Try again later, or type the model ID.',
  'connections.suggest.problem.limited':
    'Too many checks in the last hour. Try again later, or type the model ID.',
  'connections.suggest.problem.keyRequired':
    'Enter the API key to load models from the changed Base URL.',
  'connections.suggest.problem.failed':
    'Couldn’t load the model list. You can still type the model ID.',
  // The new models above the model list in the new task's run settings, with
  // an Add for each; Settings → Models offers them too.
  'connections.kept.listTitle': 'New models',
  'connections.kept.settings': 'Open Settings → Models',
  'connections.kept.new': 'New',
  'connections.kept.title': 'Also available on {name}',
  'connections.kept.hint':
    'Your provider keeps these models for this service. Adding one first checks it with this connection’s key, which uses one of your hourly checks; your provider may bill those few requests.',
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
} as const;
