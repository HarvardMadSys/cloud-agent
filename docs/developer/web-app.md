# The owner web app

The rules each owner-facing feature follows, the endpoints behind it, and what
only a browser can check. User documentation belongs to each distribution; the
app's Help link opens it (**Admin → Settings → General**, `site.docs_url`, seeded from
`AGENT_WEB_DOCS_URL`).

The built app needs Safari 16.4, Chrome 110 or Firefox 115, or a later version.
The library that finds links in Markdown (`mdast-util-gfm-autolink-literal`) and
`ReasoningLine.tsx` use lookbehind in regular expressions, and `liveStatus.ts`
uses `toReversed`. This follows from the code and a build. Nobody has tried the
app on those versions. Some styles use `:has()`, which Firefox knows from
version 121; an older Firefox leaves those rules out.

Each part of the app has a page:

- [Sidebar and conversation list](web-sidebar.md): its projects, forks and search, and the API it reads
- [New task](web-new-task.md): the page that starts a task, its suggestions, and what agents remember
- [A task's page](web-task.md): the turn it shows, how it opens, and the controls in its header
- [Stopping, forking and restoring a task](web-task-control.md): what each one ends, copies and brings back, and what goes on after a turn
- [Chat](web-chat.md): its width, turn rail and reading position, the run's status and the end of a turn
- [Steps in Chat](web-chat-steps.md): its three levels, reasoning, tool calls, to-dos and subagents
- [The composer and models](web-composer.md): a task's message box, its files, model connections and Improve prompt
- [Trajectory and Context](web-trajectory.md): a run's steps, plan and records, the Context tab, and the numbers they share
- [The workspace](web-workspace.md): the pane beside a task, with its files, changes and terminals
- [On a phone](web-phone.md): what is different on a phone's screen
- [Colours, buttons and shared parts](web-parts.md): what every page is put together from

```{toctree}
:hidden:

web-sidebar
web-new-task
web-task
web-task-control
web-chat
web-chat-steps
web-composer
web-trajectory
web-workspace
web-phone
web-parts
```

## Smaller features

- **Tooltips**: the icon-only buttons of the task header, the composers and the
  sidebar's header show their name in a tooltip, with the shortcut in a keycap
  when there is one ("⌘K" on a Mac, "Ctrl+K" elsewhere). **Steer now** and Send
  say what they do in theirs. A tooltip shows
  after half a second of hover and at once on keyboard focus, and Escape hides
  it without stopping the run. A touch shows none, except on a Fork control
  that is unavailable, where a tap says why. The button's own label stays
  its name; a tooltip that says more than the name is also its description for
  screen readers. The keycap is not part of it, since the button's
  `aria-keyshortcuts` gives the keys
  ([`Tooltip.tsx`](../../apps/frontend/src/components/ui/Tooltip.tsx)).
- **Notifications** (**My settings → Notifications**): browser notifications
  for agent questions and finished turns, per account, while the app is open.
- **Plugins** (**+ → Plugins**, before a chat's first task, up to eight):
  Claude Code and Codex take `name@marketplace` from a GitHub repository or
  public HTTPS marketplace; pi, OpenCode and Kilo take npm package names,
  optionally pinned (`@example/plugin@1.2.3`). A failed installation stops
  startup, and Fork inherits the selection.
- **Review**: an independent code-review subagent in a workspace tab, covering
  every change since the conversation's original base, told not to edit
  files. It needs a native Fork, so it cannot start from an archived chat or
  one whose context was lost.
- **Watch PR and merge**: a follow-up in which the agent watches checks and
  reviews, pushes fixes to the pull request's branch, and merges once the head
  meets the required checks and reviews. It ends with the turn's timeout.
- **A new version is available**: an open page keeps running the code it
  loaded. When the tab is shown, the window is focused, the browser comes back
  online or the change stream reconnects, the page reads `GET /deployment` from
  the web server, at most once a minute and never in its first minute. When
  the answer differs from the `AGENT_DEPLOYMENT_SHA` the page was rendered
  with, a bar under the header offers **Reload**. A composer's text is saved
  as it is typed, so a reload keeps it; files attached and not yet sent are
  not kept. A page rendered without a version never asks. While the page says
  it is reconnecting, the bar waits until the server answers.
- **This page is from an earlier version**: when a script or style of the page
  cannot be loaded, the page reads `GET /deployment` at once. If the server
  runs another release, the bar, the part that failed and the page error offer
  **Reload** instead of **Retry**, also after **Not now**. The page never
  reloads by itself. If the server runs the same release or does not answer,
  the part keeps its **Retry**. The web server keeps the files of earlier
  releases ([Deployment and rollback](operations.md#deployment-and-rollback)),
  so a part rarely fails after an update. One that fails because the connection
  was lost for a moment also offers **Reload** once the server answers with
  another release. The editor in its own tab
  and the pages without the task list do not show it.
- **Reconnecting**: a deploy or a restart can leave the API unanswered for a
  while: the browser gets no response, or the edge answers 502, 503 or 504
  with a page of its own. The task list, its projects, the open task, its
  question check, its waiting messages and a run's details then keep what
  they show and show no error of their own. While the page is visible, it
  asks the control plane's liveness check (`/healthz`) after waits that
  double from 1 second to 15 seconds. The first answer to that check or to
  any other request, an error included, ends the outage, and every read still
  waiting reads again at once. After 5 seconds without an answer, one
  **Reconnecting…** notice, or **Offline** when the browser has no network,
  appears over the top of the page, and the task list and the open task's view
  are dimmed in place. The header and the composer keep their contrast, and
  nothing on the page moves
  ([`serverReach.ts`](../../apps/frontend/src/lib/api/serverReach.ts)). An
  error the server answers with is still shown where it happened. A phone
  loses its connection often, so there nothing is dimmed, and a task's bar
  says it in place of the run's state.
- **A message without a connection**: a message whose request gets no answer
  waits, with **Waiting for connection** under it, and goes once the server
  answers again (`sendOnceReached` in `serverReach.ts`). All tries carry one
  key, so the server takes the message once. **Edit** puts the text back in
  the box; the conversation is then read again, since the message may have
  arrived with only its answer lost. Leaving the page ends the wait and keeps
  the text as the draft. A request that timed out is not sent again, since it
  may still be running, and fails as any other does; so do Watch PR, Resume
  and Retry.

Watch PR and merge works as the owner through the GitHub relay, with git and
`gh api` REST calls, so the owner needs a GitHub account that may push to the
repository. The relay refuses GraphQL, so the agent asks the owner to mark a
draft ready, and never merges a draft.
