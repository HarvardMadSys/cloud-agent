# Colours, buttons and shared parts

## Colours and other shared values

Colours, shadows, durations and typefaces are in
[`src/design`](../../apps/frontend/src/design), and `oneHome.test.ts` refuses a
colour written elsewhere. Its
[`README.md`](../../apps/frontend/src/design/README.md) says which file holds
what, what each colour means and how to change one.

## Buttons

A button of words is a
[`Button`](../../apps/frontend/src/components/ui/Button.tsx), and a link that
looks like one takes `buttonClass(look, size)` from the same file. Each look is
a set of classes in
[`controls.css`](../../apps/frontend/src/design/styles/controls.css), never fills,
borders and corners written by hand:

| `look` | Classes | Use |
| --- | --- | --- |
| `primary` | `ui-button ui-button-primary` | The one action that sends, saves or confirms: Run, Send, Save, Connect, Approve, Sign in |
| `secondary`, unless told otherwise | `ui-button ui-button-secondary` | Any other action, and a link that opens another page, such as **Open PR** or **Continue in a new task** |
| `ghost` | `ui-button ui-button-ghost` | Cancel, and quiet actions in a row or a toolbar |
| `danger` | `ui-button ui-button-danger` | Confirming something that can't be undone |
| `quiet` | `ui-button ui-button-ghost ui-button-quiet` | In the row a turn ends with. An icon alone adds `ui-button-quiet-icon` |
| `link`, which has no `size` | `ui-link` | An action among words, which looks like a link |

A button that only starts something destructive, such as one that opens a
confirmation, is secondary or ghost with `text-status-error`. `size="compact"`
is for a list row or a panel's toolbar, and `size="sm"` for 13px text.

`busy` says that what the button sent is on its way: `primary` and `danger`
keep their colour, and the other looks grey. `held` says that something else
has to end first: every look greys. Either way the button keeps the focus and
a press does nothing. `disabled` is for a button that may not be pressed, such
as Save on an empty form.

Many older buttons still write these classes out. `buttonStyles.test.ts` fails
on a solid fill with light text written by hand.

## Shared components

A style rule for every page goes in the file of
[`src/design/styles`](../../apps/frontend/src/design/styles) for what it styles, and inside
that file's `@layer` where it has one, so that a utility class still overrides
it. A rule in a file without `@layer` beats a utility class.
[`globals.css`](../../apps/frontend/src/design/globals.css) lists the files and
what each holds.

A page is put together from the parts in
[`components/ui`](../../apps/frontend/src/components/ui), so that a control
looks, moves and answers the keyboard the same way everywhere. Look here before
drawing one by hand:

| For | Use | Note |
| --- | --- | --- |
| Two to five choices, or views of one panel | [`SegmentedControl`](../../apps/frontend/src/components/ui/SegmentedControl.tsx) | `kind` says what is chosen: `radio` for a setting, `tab` for panels, `pressed` for a view |
| The tabs of a page | [`TabStrip`](../../apps/frontend/src/components/ui/TabStrip.tsx) | The rule under the current tab slides to the next one |
| The sections of a long page | [`SectionList`](../../apps/frontend/src/components/ui/SectionList.tsx) |  |
| On or off | [`Switch`](../../apps/frontend/src/components/ui/Switch.tsx) |  |
| Details that open in place | [`Disclosure`](../../apps/frontend/src/components/ui/Disclosure.tsx) | `PopupChevron` marks a button that opens a menu or list |
| A section that a row or a button opens | [`Disclosing`, `DisclosingSlot`](../../apps/frontend/src/components/ui/Disclosing.tsx), [`TableDetailRow`](../../apps/frontend/src/components/ui/TableDetailRow.tsx) | What is below slides to its new place. `DisclosedChange` does the same for a section that reads its content once it is open |
| A list whose rows come and go | [`MovingRows`](../../apps/frontend/src/components/ui/MovingRows.tsx) | `SettingsGroup` takes the same `rows` |
| A labelled field | [`FormField`](../../apps/frontend/src/components/ui/FormField.tsx) | Ties the label, hint and error to the control |
| A number with its unit | [`AmountField`](../../apps/frontend/src/components/ui/AmountField.tsx) | Its value stays in the stored unit. The reader picks the unit it is shown in, and the arrow keys change it by one |
| A list of short entries | [`ListField`](../../apps/frontend/src/components/ui/ListField.tsx) | Enter or a comma adds an entry, and pasted text adds each of its parts. `ordered` lets an entry be moved |
| A search box | [`SearchField`](../../apps/frontend/src/components/ui/SearchField.tsx) | [`useSearchText`](../../apps/frontend/src/lib/useSearchText.ts) sends what is typed: after a pause, without the spaces around it, and at once when the box is emptied |
| A dialog | [`DialogFrame`](../../apps/frontend/src/components/ui/DialogFrame.tsx) | A press outside closes it until something is typed; `closeOnScrim={false}` never lets it |
| One entry of a list, over its page | [`Drawer`](../../apps/frontend/src/components/ui/Drawer.tsx) | A dialog at the window's right edge, which covers a phone |
| A question before an action | [`useConfirm`](../../apps/frontend/src/components/ui/useConfirm.tsx), [`ConfirmInline`](../../apps/frontend/src/components/ui/ConfirmInline.tsx) | The first asks in a dialog, the second in the row it is about. Focus starts on Cancel |
| What Escape closes | [`useEscape`](../../apps/frontend/src/components/ui/escapeLayers.ts) | One press closes one layer. Popups are asked first, then panes, then the page, which stops the run. `DialogFrame` and the menus are layers already |
| The top of a page | [`PageHeader`](../../apps/frontend/src/components/ui/PageHeader.tsx) | The title, what the page is for, `BackLink` and the actions |
| A group on a page, and its values | [`Section`](../../apps/frontend/src/components/ui/Section.tsx), [`Facts`](../../apps/frontend/src/components/ui/Facts.tsx) | `look` sets the values in rows, in columns, as tiles or in one line |
| A page that only says something | [`ScreenMessage`](../../apps/frontend/src/components/ui/ScreenMessage.tsx) | Not found, no access, an error |
| A read or a request that failed | [`RetryNotice`](../../apps/frontend/src/components/ui/RetryNotice.tsx), [`ErrorText`](../../apps/frontend/src/components/ui/ErrorText.tsx) | The button says **Retry** unless given a `label`. `layout="inline"` is for a narrow place: the button is a word at the end of the message. `tone` marks a warning or a quiet remark |
| What most readers do not need at once | [`About`](../../apps/frontend/src/components/ui/About.tsx) | An info icon after the heading or label, outside it, so that it is no part of its name |
| Something to notice | [`Callout`](../../apps/frontend/src/components/ui/Callout.tsx) | `tone` is warning or error |
| Waiting | [`Bone`](../../apps/frontend/src/components/ui/Bone.tsx), [`LoadingLine`](../../apps/frontend/src/components/ui/LoadingLine.tsx), [`Spinner`](../../apps/frontend/src/components/ui/Spinner.tsx) | An outline has the height of what replaces it |
| A list with nothing in it | [`EmptyState`](../../apps/frontend/src/components/ui/EmptyState.tsx) | `boxed` where the rows would be in a box |
| More of a list or a text | [`ShowMore`](../../apps/frontend/src/components/ui/ShowMore.tsx) | Once nothing more is left and the button goes, the focus moves to the first new row |
| A filter of a list | [`FilterChip`, `AppliedFilter`](../../apps/frontend/src/components/ui/FilterChip.tsx) | The first is pressed while it applies; the second names what the list is held to, with a button that removes it |
| A state, a tag, a row of figures | [`StatusText`](../../apps/frontend/src/components/ui/StatusText.tsx), [`Badge`](../../apps/frontend/src/components/ui/Badge.tsx), [`StatStrip`](../../apps/frontend/src/components/ui/StatStrip.tsx) | A dot carries the colour; the words say the same |
| A data table | [`TableScroll`](../../apps/frontend/src/components/ui/TableScroll.tsx), [`dataTable`](../../apps/frontend/src/components/ui/dataTable.ts), [`SortMark`](../../apps/frontend/src/components/ui/SortMark.tsx) | The box scrolls sideways and keeps the first column in view |
| The menu of a section, such as Settings and Admin | [`SectionSidebar`](../../apps/frontend/src/components/features/agents/sidebar/SectionSidebar.tsx) | The bar beside the current row slides to the next one |
| A button that is only an icon | [`IconButton`](../../apps/frontend/src/components/ui/IconButton.tsx), [`RefreshButton`](../../apps/frontend/src/components/ui/RefreshButton.tsx), [`RowMenu`](../../apps/frontend/src/components/ui/RowMenu.tsx) | 32px, or 44px under a finger. `RowMenu` holds a row's less frequent actions |
| A button with words that opens a menu | [`MenuButton`](../../apps/frontend/src/components/ui/MenuButton.tsx) | For the ways to do one thing, such as Export. `note` is a line that holds for all of them |
| Copying | [`CopyButton`](../../apps/frontend/src/components/ui/CopyButton.tsx) | `useCopy` in `CopyFeedback.tsx` for a button of its own |
| A script, an output or a record | [`CodeBox`](../../apps/frontend/src/components/ui/CodeBox.tsx) | Scrolls once it is too long, and Tab then stops at it |
| The head of a side pane | [`PaneHeader`](../../apps/frontend/src/components/ui/PaneHeader.tsx) |  |
| What scrolls on its own | [`ScrollArea`](../../apps/frontend/src/components/ui/ScrollArea.tsx) | Its ends stretch and spring back where the system does that. A box with a `max-h-*` inside a page does not use it |
| An icon | [`icons`](../../apps/frontend/src/components/ui/icons.tsx) |  |

Motion comes from [`motion.ts`](../../apps/frontend/src/lib/motion.ts), and
every part keeps still for a reader who asked for less of it. A part that lacks
something gets a new property; it is not copied.

An admin page is an [`AdminPage`](../../apps/frontend/src/app/(agents)/admin/AdminPage.tsx). A read of it that failed is
a `ReadNotice`, which says so when the page still shows the answer from before.
A list read page by page is a `CursorList`, or has an `OffsetPager` where the
page is an offset into it. Its filters are kept in the address by `useQueryFilters`.
Where a row opens in a drawer, its third argument names the open row, and Back
then closes the drawer.

A list that is a page of its own is put together from
[`components/features/admin/list`](../../apps/frontend/src/components/features/admin/list).
`ListHead` is the title with its actions and tabs. Under it a `ListArea` holds
the `ListToolbar` and the `ListTable`:

- The toolbar is one line: the search, the views, and at the far end Filter and
  Refresh. Whatever else narrows or orders the list is a `ListFilter`, made by
  `choiceFilter`, `textFilter` or `linkFilter`. It stands in the panel behind
  Filter, applies at once, and is named under the bar while it applies.
- The table has the outline, the failure and the empty list too. While other
  rows are read, the ones on screen stay, dimmed. A row opens where its
  `RowName` leads, wherever it is pressed: a page, or a `Drawer` whose entry is
  in the address.
- A column with `folds` goes in a narrower list. The Tailwind variants
  `list-narrow` and `list-phone` follow the width of the `ListArea`, not of the
  window, because the sidebar can be open, closed or dragged.
- `ListStale` stands over rows from an earlier read once a later one failed.
- `ListWordsProvider` gives the parts their words on a page in the
  administrator's language.

Values that an administrator changes use the parts in
[`features/admin/values`](../../apps/frontend/src/components/features/admin/values).
[`useValueEditor`](../../apps/frontend/src/components/features/admin/values/useValueEditor.ts)
holds the unsaved changes of one editor. It knows a setting by its document and
key, and saves through one function of the type `Save`
([`types.ts`](../../apps/frontend/src/components/features/admin/values/types.ts)),
so it does not know where a value is stored. `SettingRow` is one setting, whose
control can always be edited. `ValueEditing` adds the bar of unsaved changes,
the review before a save, Undo after it, and the question before the page is
left. What a setting needs beside its value, such as a unit, the names of its
choices or what follows from a change, is a field of `SettingField`.

The pages of Admin → Settings are drawn from what `GET /admin/agent/configuration`
publishes, so a new setting is declared on the server
([`settings_pages`](../../apps/backend/cloud_agent/settings_pages)) and needs
nothing here. One layout draws every subject, with one editor, so a change that is
not saved stays while the administrator goes from one subject to another. The
Settings and Lease tabs of a server draw the same rows, and
[`ServerValues`](../../apps/frontend/src/app/(agents)/admin/servers/[id]/ServerValues.tsx)
holds what is entered on both.

What parts and pages do is shared too:

| For | Use | Note |
| --- | --- | --- |
| What a page reads from the server | [`keptRead`](../../apps/frontend/src/lib/query/keptRead.ts), [`useRead`](../../apps/frontend/src/components/providers/useRead.ts) | The first declares a read once. The second shows it: the last answer at once, a new one behind it, and both the old answer and the error where that fails. [`reads.json`](../../apps/frontend/src/config/reads.json) lists the modules that still read in their own way. Do not add to it |
| A button that sends a request | [`useAction`](../../apps/frontend/src/lib/useAction.ts) | One request at a time, whether it is out, and why it failed. In a list, `busy === row.id` marks the row. `leaving()` keeps the button busy while the browser goes to another page |
| A button whose request is out | [`Button`](../../apps/frontend/src/components/ui/Button.tsx) with `busy`, and with `held` while another is out | In a list, `busy={busy === row.id} held={busy !== false}`. `SegmentedControl` takes `held` for the same. A button that still writes its classes out has `ui-button-held` with `aria-disabled`, and its handler checks `busy` first |
| Focus after a row or a button has gone | [`useRefocus`](../../apps/frontend/src/lib/useRefocus.ts) | It takes the `data-focus` of the controls to try, in order |
| Reading again every few seconds | [`usePoll`](../../apps/frontend/src/lib/usePoll.ts) | Stops while the page is hidden, and has one read out at a time. `pollWhileVisible` is for a pace that each answer sets |
| A time that runs | [`useLiveClock`, `LiveText`](../../apps/frontend/src/lib/liveClock.ts), [`useNow`](../../apps/frontend/src/lib/useNow.ts) | One timer for the page, so times side by side change together. `useNow` is for a time to compare with a date |
| A value once it stands still | [`useSettledValue`](../../apps/frontend/src/lib/useSettledValue.ts) |  |
| A choice the browser keeps | [`accountSetting`, `browserSetting`](../../apps/frontend/src/lib/storedSetting.ts) | The first is each account's own; the second is for everyone in this browser. `accountFlag` and `browserFlag` are for on and off |
| The width of the window, or a finger | [`useMediaQuery`](../../apps/frontend/src/lib/useMediaQuery.ts) |  |
| Keeping the newest row in view | [`useFollowEnd`](../../apps/frontend/src/lib/useFollowEnd.ts) | A reader who scrolled up stays where they are. Chat and the Trajectory have hooks of their own on the same parts, in [`scroll.ts`](../../apps/frontend/src/lib/scroll.ts) |
| Something placed below a read | [`BelowRead`, `useDrawn`](../../apps/frontend/src/components/ui/BelowRead.tsx) | It waits up to three seconds, so an answer does not push it down |
| Closing a popup | [`useDismissOutside`](../../apps/frontend/src/components/ui/useDismissOutside.ts), [`usePopupMenu`](../../apps/frontend/src/components/ui/usePopupMenu.ts) | `usePopupMenu` is everything a menu needs: its keys, its place and how it closes |
| A press while the page moves | [`holdPresses`](../../apps/frontend/src/lib/heldPress.ts) | A click goes to what was pressed, though it moved before the release. The task list and Chat use it |
| Moving through a list with the keyboard | [`listKeys`](../../apps/frontend/src/components/ui/listKeys.ts) | `isComposingText` in `keyboardShortcuts.ts` tells a key that belongs to an input method |
| Files dropped on a box | [`useFileDrop`](../../apps/frontend/src/components/features/agents/attachments/useFileDrop.ts) |  |
| Drawing a change as a movement | [`AroundChange`](../../apps/frontend/src/lib/aroundChange.tsx) | With `glide.ts` for what moves, `fade.ts` for what comes and goes, and `exitGhost.tsx` for what has left the page |

Tests beside the parts and in `src/design/tests` read the source and fail on a copy
made by hand. Each lists the few places that differ on purpose, with the reason.
Add to such a list only for a control that is something else.
