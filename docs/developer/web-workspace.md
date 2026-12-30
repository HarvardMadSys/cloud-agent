# The workspace

## The workspace pane

The workspace opens on **Git** in a conversation with a repository and on
**Files** in one without. A tab the reader picks is kept for that
conversation in the browser tab. When the pane is narrower than 32rem (512px),
the Git, Terminal, Files and Environment tabs show icons instead of words, so
no tab is cut off at the edge of the bar. Screen readers still read each tab's
name, and with a mouse it shows in a tooltip. Touch screens show no tooltips,
so on a phone held upright, where the pane is that narrow, these tabs show only
their icons. The current tab is marked by its underline alone, and every tab
has one weight, so no tab changes width when it is picked. With forced colours
the current tab's underline is in the system's highlight colour, and the other
tabs show none. The tabs inside the views, such as Git's **preview** and
**diff** and Files' **All files** and **Changes**, mark the current one with a
fill, which forced colours drop, so there the current one is outlined in the
highlight colour, except while it has focus and its focus ring shows.

From 1024px wide the workspace is a column beside the conversation, and on a
phone each of its tabs is a page ([On a phone](web-phone.md#on-a-phone)). On a screen
between the two it opens as a sheet over the page, at the pane's default width
from the right edge. The page behind it is dimmed and cannot be reached, and its
**Chat**, **Trajectory** and **Context** tabs go on naming the view underneath.
Focus moves into the sheet when it opens and back to the control that opened it
when it closes. The sheet's close button, a click on the dimmed page and Escape
each close it, and an Escape while it is open never stops the run. Step and run
details open the same way
([`narrowSheet.tsx`](../../apps/frontend/src/components/features/agents/job-detail/narrowSheet.tsx)).

The Git tab shows every changed file one after another in its own scroll,
each under its name and line counts, which stay at the top while that file is
read. A file's diff, or its preview, is drawn only as it comes near the visible
part of the pane, so a change of hundreds of files draws a few at first
([`ChangedFilesStack.tsx`](../../apps/frontend/src/components/features/agents/job-detail/ChangedFilesStack.tsx)).

In a conversation without a repository, nothing is on GitHub, so the Git tab
leads with **Preview**: each changed file as the Files tab shows it, under a
line saying the files stay in the task's workspace and **Download workspace**.
When a file cannot be read, for example because the retained workspace is gone,
its preview says so and offers **Retry** and **Show the diff**, which opens
**Diff** at that file. **Diff** is the next view, and there is no **Review**
view, since no pull request can come from it. The workspace's Git ignores
Python bytecode, tool caches, `.venv` and `node_modules`, so they are not
listed or counted as changes, and the line about the workspace says so
([Temporary workspaces](operations.md#temporary-workspaces)).

The Git tab says there are no changes only after a read of the workspace found
none. While its first read is on the way it says it is loading. When the turn's
workspace cannot be read yet, as before a host takes the turn, it says
**Workspace not ready** and that the changes show once it is ready. The host
returns at most 2 MiB of a Git read (the **Largest command output** host
setting). A larger diff, such as thousands of generated files or one very large
file, is answered with 413, and the tab says the changes are too large to
preview there. It offers **Open Files**, whose **Changes** list names every
changed file unless the names alone pass that limit, and, without a repository,
points to **Download workspace**
([`GitReadState.tsx`](../../apps/frontend/src/components/features/agents/job-detail/GitReadState.tsx)).
When the status read below already found the diff too large, the tab says so at
once without asking for it; **Refresh** reads it. The header's **Changes**
count and the Git tab's count come from the lighter status read, which leaves
out the same ignored files as the diff. Once the Git tab has read the diff, both
count the files it lists. That can lower the count: a status names both ends of
a rename, which the diff shows as one file, and it names a file that was
committed and then changed back, which the diff leaves out. Of several reads,
the one that began last counts, in whatever order they answer. While there is no
count, the header's badge shows a dash, and its tooltip says that the files are
being counted, that they could not be counted, or, while a live turn's status
was read before the turn had a workspace, that they have not been counted yet. A
failed status read is made again up to six times, with pauses that grow to
about a minute, then whenever the window gets focus. The first read after a
reload of the task counts as one of the six, so during an outage a live turn,
which reloads whenever its stream fails, can use them up sooner. A read that is
answered starts the six again. A refusal, such as a 403 or a 404, is not made
again. The status is read again when the turn's state changes and when the
reader leaves the Terminal tab, where a command may have changed a file
([`useTurnGitMetadata.ts`](../../apps/frontend/src/components/features/agents/reading/useTurnGitMetadata.ts)).
The status read names up to 200 changed files; a longer
**Changes** list in Files is read when it is shown. From 1,000 files on the
counts are rounded down to two figures with a plus, such as 2.4K+ in English
and 2400+ in Chinese, and the **Changes** tooltip gives the exact count
([`changeCount.ts`](../../apps/frontend/src/components/features/agents/workspace/changeCount.ts)).

Git's diffs, and a turn's recorded diffs, show only the hunks. Git's header
lines (`---` and `+++`, file modes, similarity, renames, copies and binary
notes) are left out, and what they said shows as a label above the diff:
added, deleted, renamed or copied from a path, a mode change, a change of
type, or binary. A file with no hunks, such as a pure rename, says it has no
lines to show
([`diffDisplay.ts`](../../apps/frontend/src/components/features/agents/workspace/diffDisplay.ts)).

In **Diff**, a changed image or SVG shows **Before** and **After**, and an SVG
its lines under them. An added file has only **After**, a deleted one only
**Before**
([`DiffImages.tsx`](../../apps/frontend/src/components/features/agents/workspace/DiffImages.tsx)).
**Before** is the file in the commit the diff is measured from, read by
`GET /v1/agent/jobs/{job_id}/git/file` up to 10 MiB. An image stored in Git
LFS is not shown, nor an SVG whose references draw too much
([Workspace files](#workspace-files)). A recorded turn's diff shows no images,
since the workspace may have changed since.

## Workspace pane keyboard

In the workspace, Git, file and terminal tab strips, Left/Right, Home and End
select a view. A wide Git pane lists the changed files beside them, and a
narrow one has a **Jump to a file** selector that stays at the top, so the
diffs keep the full width. Choosing a file in either brings it to the top of
the pane and moves focus to its name. Opening a file in a narrow pane focuses
its preview, and **Back** or Escape returns to that file in the list.

## Workspace files

The **Files** pane shows the retained sandbox's repository, read-only. Paths
stay inside the repository: absolute paths, parent traversal and `.git` are
refused, and symlinks are not followed. A long folder listing says what it
left out. Copy offers only complete files within the preview limit, 512 KiB at
most, and **Download file** any file of up to 10 MiB. Images get a preview,
scaled down to fit the pane, and HTML shows as escaped text. In a conversation without a repository, **Download
workspace** saves the workspace as one `.tar.gz` without `.git` and metadata
files, and refuses a workspace over the server's limit
([Temporary workspaces](operations.md#temporary-workspaces)).

Where an administrator turned it on, **Open in VS Code** opens the workspace in
an editor, in a tab of its own
([VS Code in the browser](operations.md#vs-code-in-the-browser)).

A Markdown file reads as a document, rendered the way GitHub renders it, and
**Source** shows its text. A link to a heading moves within the document, a
relative link opens that file in the pane, and any other link opens in a new
tab. A picture the repository holds is read like any other file; a picture
from anywhere else is never fetched and stays a link. HTML in the file stays
text, except that comments are dropped and `<br>` breaks the line. Markdown that
nests too deeply or holds too much to draw, such as a table of more than about
10,000 cells, is shown as written, in an answer too. **Full screen** in the
workspace's tab bar gives the workspace the whole window, and Esc, pressed
outside a text box or the terminal, gives the page back.

A **PDF** shows its pages one under another, with the page number and a zoom
([`WorkspacePdf.tsx`](../../apps/frontend/src/components/features/agents/workspace/WorkspacePdf.tsx)).
PDF.js, its worker and the fonts and character maps a file may need come from
this app, and only once a PDF is opened. The document's own scripts never run,
and a page is drawn only while it is near the view.

Three more kinds of file have a preview beside their **Source**, all drawn from
the bytes the pane already read
([`filePreview.ts`](../../apps/frontend/src/components/features/agents/workspace/filePreview.ts)):

- An **SVG** is drawn by an `<img>` from a `data:` address, so its scripts never
  run and nothing it names is loaded. A `blob:` address would belong to the
  app's origin, where opening the picture in a tab of its own could run them.
  The `<img>` is in a sandboxed frame
  ([`DrawingFrame.tsx`](../../apps/frontend/src/components/features/agents/workspace/DrawingFrame.tsx)),
  which desktop Chromium draws in another process, so the page answers while a
  costly drawing is drawn. Notebooks and **Diff** show theirs the same way.
  Each reference in it, such as a `<use>`, draws what it names once more. Where
  that adds more than about 50,000 elements, the file shows as its source
  ([`svgReferences.ts`](../../apps/frontend/src/components/features/agents/workspace/svgReferences.ts)).
- A **CSV or TSV** file is a table whose header row stays in view. A press on a
  heading sorts by it, up, then down, then back to the file's order. The first
  5,000 rows and 100 columns load, 500 rows are drawn at a time, and a line
  above gives the full counts and what was left out.
- A **Jupyter notebook** (format 4) shows its cells in order: Markdown,
  highlighted code, printed text, errors and pictures. HTML and JavaScript
  outputs never run. The plain text saved beside one is shown in its place, and
  without any it says **HTML output, not shown**. All its Markdown together may
  hold three times what is drawn of one text; beyond that, the cells and outputs
  that hold the most are shown as written. A notebook that cannot be read shows
  as text.

The pane's file list has two tabs: **All files**, the workspace's tree, and
**Changes**, the files the diff names. A folder with nothing in it says so.
When the workspace has no files and no changes, as a new conversation without
a repository does, the pane says it has no files yet and offers **Refresh
files** in place of the tree and preview.
