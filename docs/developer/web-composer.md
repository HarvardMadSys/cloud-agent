# The composer and models

## A sent follow-up

A follow-up that starts the next turn appears at the end of the transcript as
soon as it is sent, dimmed and marked **Sending…** until the server has it, and
the message box empties at once. The browser keeps the text as the chat's
draft until the server answers, so a reload during the send still has it. A
failed send puts the text back in the box, ahead of anything typed since, with
the reason under the box. Sent again unchanged, it reuses the request's
idempotency key, so a send that did reach the server is not made twice. The
message stays at the end of the transcript until the page has read the new
turn, whose own copy then replaces it. A message sent while a turn runs stays
in the box until the server answers, and then shows in the queue above the
box.

What sent a message often goes with it: Send is disabled at once, and the card
with **Retry** goes when the page shows the next turn. If it had the focus, the
message box gets it, or on a touch screen, where the box would bring up a
keyboard, the conversation. A reader who has moved the focus meanwhile keeps it
there. One rule does this for a task and for a side chat
([`useMessageSend.ts`](../../apps/frontend/src/components/features/agents/composer/useMessageSend.ts)).

A message sent into the running turn with **Steer now** shows where the turn
took it, as the owner's bubble marked **Steer · Trajectory step N**, and the
Trajectory lists it as a **User** step marked **Steer · during step N**. N is
the number of the agent's last step in that turn before the message arrived, as
the Trajectory numbers the turn's steps (`numberSteps`). Chat's mark names the
Trajectory because Chat counts a turn's steps in its own way, by its calls. The
number is there with the message, and the steps are not numbered again for what
the turn does after it (`steerReader.ts`). It can still change while the answer
that the message came into is being written, which counts only if it says
something, and when an earlier attempt or the prompt of the turn is read after
the message. A message shown from its stored copy, as while the conversation's
history loads, reads **Steer** alone. On a screen narrower than 640 px, the mark
takes at most two fifths of its Trajectory row and ends in an ellipsis, and its
tooltip has the whole text
([`SteerBadge.tsx`](../../apps/frontend/src/components/features/agents/SteerBadge.tsx)).

The new turn's workspace status cannot be read until a host takes the turn:
the server answers `available: false`. Until the turn leaves the queue, or a
read of it finds the workspace, the header's **Changes** count keeps the
status the previous turn read.

Sources: [`useConversationQueue.ts`](../../apps/frontend/src/components/features/agents/job-detail/useConversationQueue.ts),
[`useComposerDraft.ts`](../../apps/frontend/src/components/features/agents/composer/useComposerDraft.ts)
and [`useTurnGitMetadata.ts`](../../apps/frontend/src/components/features/agents/reading/useTurnGitMetadata.ts).

## The composer's layout

Under the message box, one row holds the **+** menu, **Prompt options**, the
model and reasoning pickers, and **Steer now** or Send. The row is a size
container (`composer-controls` in `composer.css`). From 640px, in a composer
narrower than 36rem, as beside the workspace or the inspector, it hides the
words that repeat a control's name, such as **Reasoning** and **Auto only**,
and cuts the model's name short, so the row does not wrap. On a phone the box is
one row ([On a phone](web-phone.md#on-a-phone)).

The message box starts at one line, grows to eight and then scrolls. Its
popovers (the **+** menu, **Prompt options**, the model and the reasoning
level) follow the new-task composer's rule. This composer rests at the bottom
of the window with no room under it, so they open above it.

Between the message box and that row, one line of chips names what is selected
for the message besides its text (`ContextBar.tsx`). In a new task these are
the MCP servers, SSH servers and plugins turned on, a goal typed with `/goal`,
an environment other than the project's default, and the skills. In a
follow-up they are the MCP servers, the SSH servers and the skills. The page
reads a conversation's SSH servers when the **+** menu opens, so their chips
come after that. A follow-up's `/goal` sets the goal and sends nothing else,
so its line has the goal alone. The line shows only once something differs
from a default message: a follow-up with the last turn's skills and no server
has none. A server's chip turns it off, and the others open the dialog where
they are chosen, which gives focus back to the message box. Files keep their
own chips above the text. The line never wraps; it scrolls sideways. It gives
no token total, because nothing has measured the message before it is sent. A
follow-up's line ends with the size of the tool schemas in the latest
request's run, when the request meter measured them. Its tooltip says that the
size is estimated.

An agent outside the config's `goal_runtimes`, such as Grok Build, has no goal
in the slash commands or the **+** menu. A `/goal` typed anyway is not sent, and
a line under the box says why. The API refuses such a goal with
`goal_unsupported`, at the start of a task, in a set and in a resume. A goal that
such a chat already has can only be paused and cleared.

On the Trajectory and Context tabs the composer is one line high, with no
controls, until it is used. Focus, a draft, an attachment or open prompt options keep it
whole. It folds again once focus has left it and the press that moved focus
has ended, so a click on a step row selects the row under the pointer
(`composerRest.ts`). Skills and tool permissions, opened from the **+** menu,
give focus back to the message box when they close, on every tab: the menu
item that opened them is gone by then. The queue of messages waiting to be sent is one line
there too until the reader opens it, and lists at most 8rem when open. While
it is folded, that line says **Not sent** when the server refused a message,
whose reason is in the list. Chat keeps the whole composer, and its queue
stays open unless the reader folded it.

A status line 28px high sits on the message box's top edge. It says how many
of the shown turn's to-dos are done (**To-dos 6 of 6**), which opens the
**To-dos and subagents** pane, and gives the task's elapsed time and tool
calls (**Elapsed 2m 48s · 45 tool calls**), which open the Context tab
([Conversation numbers](web-trajectory.md#conversation-numbers)). When the agent adds to-dos
while the pane is closed, the to-dos are marked for 2.4 seconds, with a pulse
unless the reader asked for reduced motion. The to-dos the page finds while it
reads the conversation are its history and are not marked. While the run is
live, a dot before the time pulses. The line keeps its height while it has
nothing to say, so the box stays where it is when the first number arrives.
On a phone the line keeps the to-dos alone, and a task with none has no line
there, since each line of the box's block comes out of the transcript's
height; when to-dos first come mid-run, the line takes 28px from the
transcript's window, and a reader following the end stays at it. The note
that a sandbox stopped for inactivity shows under the box once the reader
starts writing ([Idle sandboxes](web-task-control.md#idle-sandboxes-and-tasks-that-cant-continue)).

With the turn rail, **Back to bottom** sits under it, 16px above the composer,
in the 2.5rem the column leaves the rail at its right. Without the rail it has
the same place from 53rem of Chat (848px at the default root font size), where
the column's own margin holds it (`backToBottomBeside` in
`TranscriptOverlays.tsx`). In both it covers neither the text, a step's row nor
**View execution** at the right edge. In a narrower Chat it sits over the
transcript, at the right end of the composer's top edge, above the status line;
the text beside it shows down to the composer and can be pressed, and the
column keeps its full width. It is solid, with a shadow.

The row that holds the chat column and its side panels is a grid of one row.
The chat column is the first track, `minmax(0, 1fr)`, and each pane open
beside it adds a track of its own width, so opening a pane narrows the column
and its views lay out again in what is left; a pane shown as a sheet takes no
track. [`main-column.spec.ts`](../../apps/frontend/e2e/main-column.spec.ts)
opens the Changes panel beside the Context tab at 1084 and 1024px wide and
checks that nothing in the column runs under it. The row clips what overflows
it and cannot scroll (`overflow: clip` in `JobDetail.tsx`). The transcript's
visually hidden status text is positioned against the column, outside the
transcript's scroller, so the row had content below its end. When something
brought that text into view, the row scrolled: the chat column moved up and
a blank band stayed under the composer until a reload.

The composer's sticky block, its status line included, takes in the chat
column's 16px bottom padding (`JobComposer.tsx`). The block ends at the
transcript's lower edge both at the end and while the reader scrolls back, so
the box stays where it is between the two. Sitting above that padding, the
block dropped 16px as the reader began to scroll back and rose again at the
end.

[`steady-layout.spec.ts`](../../apps/frontend/e2e/steady-layout.spec.ts)
checks these in a browser at 1046x685, with a run streaming.

## Files sent with a prompt

A prompt that carried files shows them as chips over its bubble: a file's name
and size, and an uploaded folder as one chip with its file count. The chips
come from the job's `attachments`, which the conversation's history also
returns for its earlier turns. The agent reads the files under the sandbox's
`/uploads`, which the workspace browser does not list, so a chip gives that
path in its hover text and opens nothing. A follow-up that starts the next turn
shows its chips from the moment it is sent.

Sources: [`SentAttachments.tsx`](../../apps/frontend/src/components/features/agents/conversation/SentAttachments.tsx)
and [`attachedFiles.ts`](../../apps/frontend/src/components/features/agents/adapt/attachedFiles.ts).

## Models and the composer picker

**Settings → Models** (`/settings/models`) manages the models an owner's tasks
run on. Deployment-provided models come first, by name; the owner's personal
connections fold beneath them and open for a link with
`#settings-connections`. In the composer's model list, provided models and
then the owner's enabled connections are listed under a label per source:
**Included · *name*** for a provided connection and **Your connection ·
*name*** for the owner's own. An owner's own connection overrides a provided
model of the same name. A provided model shows the description its
administrator wrote under it and, where the administrator recommends it, a
**Recommended** tag
([operations](operations.md#provided-models)). Where the
deployment lets the agent run on its owner's own subscription, New task's
model list has that plan's models after them, under **Your *account*
plan**; choosing one runs the agent on the plan, and a badge beside the run
settings chip then names the plan with the way back
([Bring your own subscription](operations.md#bring-your-own-subscription)).
Beside the plan's label, a short state says whether the owner is signed in
before the task starts: **Signed in** where the deployment keeps the sign-in to
that agent (`GET /v1/agent/subscription-logins`, read once per config), an
interactive **Sign in** action where the deployment keeps sign-ins for that
agent (Codex, Grok Build or Muse Code) and the owner has not signed in yet, and
**Per-task sign-in** for agents whose vendor terms forbid keeping credentials
across tasks (Claude Code and Antigravity). Clicking **Sign in** (from the Model
menu, the composer hint line, or **Settings → Models → Your subscriptions**)
opens a guided sign-in dialog backed by a disposable host sandbox running the
unmodified CLI (`POST /v1/agent/subscription-logins/{runtime}/sign-in`),
extracting the vendor verification link and one-time code while keeping raw
terminal output available in a collapsible drawer. For per-task agents, the
sign-in still runs inside the task's own sandbox once the first turn creates it,
with guided copy/paste controls layered above the Terminal tab. A follow-up
keeps its parent's model and connection together, and marks the selection
unavailable rather than switch to another source with the same model name.

Under a provided model, one line gives the context size and the input and output
prices its provider lists (*200K context · $0.30 in / $1.20 out per 1M
tokens*). A part the provider does not list is left out, and a listed price of
zero reads *$0.00*; prices whose unit is in doubt are left out
([operations](operations.md#provided-models)). While a row shows either, hovering
over the group's heading or its models says that the deployment pays and that
the figures are the provider's listed values, and a screen reader reads it with
the group. A model with no description and nothing listed, and every model on
the owner's own connection, shows its ID alone. The follow-up and Side chat model menus show the
same. [`provided-model-facts.spec.ts`](../../apps/frontend/e2e/provided-model-facts.spec.ts)
checks both at 1084 x 685 and 404 x 685 in both languages.

A connection card shows **Edit** and **Disable** (or **Enable**) beside its
name. **Delete** is in the card's **More** menu, in the error colour, and
opens the card's confirmation; nothing is sent before its red button, which
names the action and the connection, such as **Delete House models**. Each model
names the agents it works with and, for the agents that cannot use it, the API
checks they needed that did not pass, each with what it found, worded by the
page from the check's category (`unavailable` and `protocols` in the model's
status), never from the provider's own answer. Such a model's row, and
one where a check could not tell whether an API works, also has
**Re-check**, which runs that model's checks again with the saved key and
draws the card from the answer; a check that still cannot finish keeps what
it found before. Under its
models, the card's **Details**, closed until opened, lists each model's
reasoning levels for each agent and holds **Refresh reasoning levels**. The
page keeps whether a card's Details is open while it draws the card anew for
each version of the connection, a refresh's answer included.

When the sign-in provider keeps models for this deployment
([operations](operations.md#models-the-provider-keeps-for-this-deployment)),
the owner's connection cards offer each one none of the owner's connections
lists, each on a row with an **Add** button and, above them, what adding one
costs. A model is new when it is offered and the browser has not yet shown it
in the new-task composer's run settings panel; the cards mark these **New**,
and the run settings chip shows a dot while there are any. The panel lists them
under its models, in the same scrolling list, each marked **New**, with an
**Add** that does what the card's does, what adding costs, and **Open Settings
→ Models**, which links to `/settings/models#settings-new-models`. While any is
unseen, the top of the models' column says how many are (*3 new models
available*); pressing that gives the first **Add** focus, which brings the new
models into view. A model is seen once its row has been in view, its **Add**
has had focus, or it was added. A seen model is remembered in this browser, so the
cards no longer mark it **New**, and the dot goes once every model is seen;
the panel keeps listing them until the page is left. Once a model is added,
the next **Add** takes focus, and once the last is added the list goes and
focus returns to the models. The Models page opens the connections section for that address, and once the
offers are read scrolls to the first card's offered models with a new one,
unless the owner has scrolled, pressed a key or clicked since. The
composer asks for the offers (`GET /v1/agent/model-connections/kept-models`)
only while `/v1/agent/config` says `kept_models`, and not while
the owner runs on their own subscription. **Add** sends `{model}` to
`POST /v1/agent/model-connections/{id}/models`, which verifies that model with
the saved key and adds it as an edit would.

The Models page asks for `/v1/agent/config`, the owner's connections and the
offers at the same time; none of the three waits for another. Once the
connections are read, it asks for the offers again only while one of the
enabled ones is `relayed`, which every answer about a connection carries, so a
save that makes one eligible counts at once. The next visit shows the last
connections and offers at once and reads them again behind. Both are kept for
the signed-in account, in this tab's memory, until a connection changes in any
tab ([`lastModelAnswers.ts`](../../apps/frontend/src/components/features/agents/models/lastModelAnswers.ts)).
The sign-ins kept for the owner's tasks are drawn once the connections above
them have their length, or after three seconds, so an answer does not push them
down.

Another device may have changed a connection since, and the server does not
refuse an edit made to an old version, so a change pressed on the last
connections waits until they are read again. It is sent only to the version it
was pressed on. Where the connection has changed, its card or form shows the
newer version and says that nothing was done; where it is gone, the page says so
and gives focus to what is next. When the reader leaves the page first, the
change is still sent, or a toast says why it was not. Only a press that would
begin a sign-in trip is dropped then, without a word: it would take the reader
from the page they went to. Once the session has ended or changed, nothing is
sent or said. An open form follows a newer version in the fields its owner left
alone, keeps models added or removed on either side, and closes when its
connection is gone. A key typed for a Base URL that has changed since is
cleared, and the form asks for it again. After a change whose end is not known,
the connections are not kept for the next visit
([`useConnectionList.ts`](../../apps/frontend/src/components/features/agents/models/useConnectionList.ts)).

The **Usage** page draws each section once the lists above it are read, in the
same way. A link to a section that is not drawn yet, such as the one `/context`
gives to Context insights, reaches it when it is, unless the reader has scrolled
or moved the focus since
([`BelowRead.tsx`](../../apps/frontend/src/components/ui/BelowRead.tsx)).

[`new-models.spec.ts`](../../apps/frontend/e2e/new-models.spec.ts) checks the
chip's dot, the new models' layout and keyboard use in the panel at 884 x 685
and 404 x 685, the landing in Settings, and a card's More menu and Details in
Chromium.

Sources: [`ModelsSettingsView.tsx`](../../apps/frontend/src/components/features/settings/ModelsSettingsView.tsx),
[`ProvidedModelsCard.tsx`](../../apps/frontend/src/components/features/settings/ProvidedModelsCard.tsx),
[`ModelConnectionCard.tsx`](../../apps/frontend/src/components/features/settings/ModelConnectionCard.tsx),
[`RowMenu.tsx`](../../apps/frontend/src/components/ui/RowMenu.tsx),
[`providedModels.ts`](../../apps/frontend/src/components/features/agents/models/providedModels.ts),
[`modelSource.ts`](../../apps/frontend/src/components/features/agents/composer/modelSource.ts),
[`modelMenu.ts`](../../apps/frontend/src/components/features/agents/composer/modelMenu.ts),
[`planSignIn.ts`](../../apps/frontend/src/components/features/agents/composer/planSignIn.ts),
[`SubscriptionMode.tsx`](../../apps/frontend/src/components/features/agents/composer/SubscriptionMode.tsx),
[`OfferedModels.tsx`](../../apps/frontend/src/components/features/agents/models/OfferedModels.tsx),
[`newModels.ts`](../../apps/frontend/src/components/features/agents/models/newModels.ts),
[`useNewModels.ts`](../../apps/frontend/src/components/features/agents/composer/useNewModels.ts)
and [`NewModelsSection.tsx`](../../apps/frontend/src/components/features/agents/composer/NewModelsSection.tsx).

### Improve prompt

**Improve prompt** in the composer sends the draft to the model the composer
has selected and shows the fuller prompt it returns in the **Prompt options**
popover, beside the draft, whole, in a box that scrolls. The draft does not
change until the owner chooses **Use this**; **Keep mine** sets the result
aside. After **Use this**, **Revert** puts the owner's draft back until the
prompt is edited or sent.
With **Ask clarification questions first**, the model returns two to four
questions, and the result uses the answers. Nothing is sent to an agent: no
job or message is created, and the draft is not stored or logged. On the
new-task page and in a conversation, the control is behind the composer's
**Prompt options** button.

While a request runs, another press does nothing, and the button keeps the
focus and shows a spinner with **Improving…**, or **Preparing questions…** when
questions come first.
**Cancel** beside it stops the request; once the questions are answered,
**Generate prompt** shows the spinner instead. No status line appears under
the controls, so the composer does not move; a screen reader hears the same
words from a polite live region. **Use this** and **Generate prompt** are
secondary buttons, so Run or Send is the only primary button on screen.

Run and Send stay enabled while a request runs and while its result waits,
and they send the draft in the box. Sending, editing the draft, or changing
the model or its connection drops the request in flight and any result not
yet used, so a late answer is never offered for a newer draft.

The control plane makes the call, on the selected model's connection and no
other, with the rules a connection verification follows: the model must be
listed and verified, the Base URL is guarded, no redirect is followed, and
only the category of a failure is answered. The owner's key, or a provided
connection's, is decrypted in the control plane for that one call.
The call on the owner's own connection is billed by the owner's provider.
One on a provided model is added to the owner's use of that model. Each owner
may start 30 prompt improvements an hour and run one at a time, counted per
control-plane process.

`POST /v1/agent/prompts/rewrite` takes
`{prompt, model, model_connection_id, clarify, answers}` and answers
`{kind: "questions", questions}` or `{kind: "prompt", prompt}`. The draft is
at most 32,000 characters, with at most four answers.

Refusals: `model_not_available` (409: the model is not listed, verified or
enabled on that connection), `rewrite_in_progress` (409), `rewrite_limit`
(429), `rewrite_rate_limited` (429, the provider's own limit),
`rewrite_provider_failed` (502, the owner's provider), `invalid_rewrite` (502,
the model's answer was not an improved prompt), `model_starting` and
`rewrite_unavailable` (503), and `invalid_rewrite_request` (422, naming the
fields). No response echoes the draft.

Sources: [`PromptRewrite.tsx`](../../apps/frontend/src/components/features/agents/composer/PromptRewrite.tsx),
[`usePromptRewrite.ts`](../../apps/frontend/src/components/features/agents/composer/usePromptRewrite.ts)
and [`prompt_rewrite.py`](../../apps/backend/cloud_agent/application/messages/prompt_rewrite.py).
