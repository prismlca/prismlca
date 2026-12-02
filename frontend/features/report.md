# Report

The Report page has two tabs. "Full reports (AI)" are stored reports whose chapters the AI writer drafts;
"Short reports (w/o AI)" are built from the model's data alone, every time, and are not stored. This page
maps the short report, what a full report offers without a model, and how an external agent reads a
report and opens it at a chapter; having a chapter written costs money and is not driven in a check.

## Sub-features

- Short report: title and language; subject (reference process, amount of the functional unit, scenarios
  to compare with); indicators (a family chooser and tick boxes, and from two indicators on a "Leading
  indicator" choice); breakdown and charts; contents (which chapters); appearance (theme and palette).
- "Leading indicator" (full reports: under "Scope & indicators"; short reports: under "Indicators") picks
  among the chosen indicators the one the report leads with: it moves to the front of the list, so it is
  printed first and the summary figure, the contribution analysis and the elementary flows are read
  against it; its hover help (ⓘ) says so. Choosing another one marks the written chapters whose
  referenced tables or figures now show another indicator. Until one is chosen, a ★ indicator with
  "climate" in its name leads when it is among the picks, otherwise the first by name; a new report starts
  that way too.
- "Clear difference from" (full reports, under "Scope & indicators" once a scenario is compared) is the
  percentage below which a difference between variants is still named but read with caution, and no variant
  is called better on its strength (5 % by default); the writer's brief and the check both use it.
- "Translate study texts" (full reports, in the "Title & language" group) also translates the
  indicator names; "Write all" does it first on its own when they are still in English, and its dialog says
  so. A non-English report then names its indicators in that language in captions, tables, the comparison
  charts and the methods table, which lists each name beside its full method; dataset and flow names stay
  as the database spells them, and the methods chapter says so in one sentence. While it translates, the
  foot of the rail shows a bar, the count of texts done and "Cancel".
- When a chapter write or a "Write all" run ends while the full-report tab is showing, the "Chapters"
  group opens and scrolls into view, so its badges and messages are in sight.
- "Generate" typesets it into a preview with page navigation and zoom; "Save PDF" writes the file.
- Full reports: create, delete, update data, export sources, preview, render PDF — the chapters
  themselves are written by the AI writer.
- A chapter's text can also be typed by hand in its editor ("Edit this chapter"); it is saved when the
  text box loses the focus. Every change keeps the wording it replaces: "Earlier wording" in the editor
  lists the last ten with who made each and when, compares the one picked with the present text, and
  "Put it back" restores it.
- "Revise…" in the chapter editor asks the writer for a targeted change in the author's own words. Before
  the run the dialog shows the estimated cost and the chapter's additional instructions, which still
  apply; after it, the changed sentences against the old ones as the document prints them, and "Store
  revision" or "Discard". A declined request or a refused result says why and stores nothing. The button
  is disabled, with the reason as its tooltip, on a locked or empty chapter, while a writer runs, while a
  draft is held, on a chapter that needs an update, and while a question to the author is open.
- A text the check refused is held as a draft in the chapter editor ("Check & store", "Discard draft").
  A draft written against an earlier wording of the chapter is refused, and the note under it says so.
- "Render PDF" and "Export sources" ask before exporting while chapters a model wrote wait for
  "Approve report"; "Export anyway" exports with "Draft" on every page. The question says how many
  chapters are new and how many need an update before they can be approved ("run “Update report”, or
  edit them yourself") — "Approve report" does not take those.
- The chapter list of a full report: one row per chapter with its title, its state and its controls
  (write, edit, lock, delete); drag a row or use its handle to reorder. A locked chapter is neither
  written nor deleted: both buttons are disabled, with "Locked — unlock it first" in their tooltips.
- For an external agent (MCP): `report_read` lists the reports of the session's model and reads their
  chapters, and `canvas_view` action="open_page" page="report" with `chapter` switches the window to this
  page, selects the report and scrolls to that chapter's row, which is outlined for a moment.
- `report_edit` changes a chapter's text or writes an empty chapter from outside. The page shows the change
  as soon as it is stored, without touching a chapter open in the editor; the row reads "Edited by ‹client›"
  (or "Written by ‹client›") beside its state "New", and the editor's foot says the same, with the time
  of the change on the computer's own clock. A chapter open in the editor, or being written, is refused
  to the agent. An open point of the second reader stays on the row ("1 point") when the change left its
  sentence as it was, and the editor says under "The second reader still doubts …" that it was raised
  before the chapter was changed from outside; a point about a sentence the change touched goes with the
  earlier wording.
- `report_outline` adds, renames and moves chapters from outside, takes a chapter out again and fills the
  abbreviation list; the list shows each change as soon as it is stored. An empty chapter a client added
  reads "Added by ‹client›". A title being typed in the list stays as typed, and is stored when the field
  is left. Deleting a chapter waits on a card in the External agents panel that names the chapter, the
  report and how much text goes.

## How to get there

The "Report" row in the navigation, once a model is open. The page opens on "Full reports (AI)".

## Driving it with control-prism

A short report of the seeded `bottle` model (see model.md) on GWP100, saved as PDF:

```sh
node scripts/control-prism.mjs click "css=.navitem >> has-text=Report"
node scripts/control-prism.mjs click "role=tab:Short reports (w/o AI)"
node scripts/control-prism.mjs select "role=combobox:Reference process" bottle
node scripts/control-prism.mjs click "role=button:/^Indicators/"
node scripts/control-prism.mjs click "role=button:+ Add indicator >> visible"
node scripts/control-prism.mjs select "role=combobox:Method family >> visible" "IPCC 2021"
node scripts/control-prism.mjs click "role=checkbox:★ climate change / global warming potential (GWP100) kg CO2-Eq"
node scripts/control-prism.mjs click "role=button:Done"
node scripts/control-prism.mjs click "role=button:Generate"
node scripts/control-prism.mjs wait enabled "role=button:Save PDF" --timeout 300000
node scripts/control-prism.mjs click "role=button:Save PDF"
node scripts/control-prism.mjs wait download "/\.pdf$/"
```

The PDF lands in the session's download folder as "<model> — LCA report.pdf"; `pdftotext` shows its
numbers (the result table reads "climate change / global warming potential (GWP100) kg CO2-Eq 2" for the
recipe in model.md). Doubling "Amount (functional unit)" doubles them.

The leading indicator of a short report, on the same model: tick two CML indicators, lead with the one
ticked second, and the PDF lists it first:

```sh
node scripts/control-prism.mjs click "role=button:+ Add indicator >> visible"
node scripts/control-prism.mjs select "role=combobox:Method family >> visible" "CML v4.8 2016"
node scripts/control-prism.mjs click "role=checkbox:★ acidification kg SO2-Eq"
node scripts/control-prism.mjs click "role=checkbox:★ climate change kg CO2-Eq"
node scripts/control-prism.mjs click "role=button:Done"
node scripts/control-prism.mjs wait value "role=combobox:Leading indicator >> visible" "/acidification/"
node scripts/control-prism.mjs select "role=combobox:Leading indicator >> visible" "climate change"
node scripts/control-prism.mjs hover "role=button:About Leading indicator >> visible"
node scripts/control-prism.mjs wait visible "role=tooltip >> text~=Choosing another moves it to the front"
node scripts/control-prism.mjs click "role=button:Generate"
node scripts/control-prism.mjs wait enabled "role=button:Save PDF" --timeout 300000
node scripts/control-prism.mjs click "role=button:Save PDF"
node scripts/control-prism.mjs wait download "/\.pdf$/"
```

`pdftotext -layout` then shows climate change above acidification in the results table. The full
report's field is the same control: a fresh full report already has five indicators, so open "Scope &
indicators" and choose there. The Full reports tab stays in the page while the short one is shown, so
`>> visible` picks the field of the tab in view.

The earlier wordings of a chapter of a full report, typed by hand (nothing here asks a model):

```sh
node scripts/control-prism.mjs click "role=tab:Full reports (AI)"
node scripts/control-prism.mjs click "role=button:New report"
node scripts/control-prism.mjs click "role=button:Edit this chapter >> nth=1"
node scripts/control-prism.mjs type "role=dialog:Introduction >> role=textbox:Text" "First wording." --commit
node scripts/control-prism.mjs type "role=dialog:Introduction >> role=textbox:Text" "Second wording." --commit
node scripts/control-prism.mjs wait visible "role=button:Earlier wording"
node scripts/control-prism.mjs type "role=dialog:Introduction >> role=textbox:Text" "Third wording." --commit
node scripts/control-prism.mjs click "role=button:Earlier wording"
node scripts/control-prism.mjs select "role=combobox:Earlier wording" "/First wording/"
node scripts/control-prism.mjs click "role=button:Put it back"
node scripts/control-prism.mjs click "role=button:Edit this chapter >> nth=1"
node scripts/control-prism.mjs wait value "role=dialog:Introduction >> role=textbox:Text" "First wording."
```

Up to the run, "Revise…" costs nothing: the dialog, its estimate (priced at the writer's and the
reader's prices — with OpenRouter they are asked there, which needs `--keys`) and closing it again.

```sh
node scripts/control-prism.mjs click "role=button:Edit this chapter >> nth=1"
node scripts/control-prism.mjs click "role=button:Revise…"
node scripts/control-prism.mjs wait visible "text~=Estimated cost:"
node scripts/control-prism.mjs type "role=textbox:What should change" "Shorten the first sentence."
node scripts/control-prism.mjs wait enabled "role=dialog:/^Revise “/ >> role=button:Revise"
node scripts/control-prism.mjs press Escape
```

The picker (`"role=combobox:Earlier wording"`) appears from the second earlier wording on; with one, the
dialog names it in a line above the comparison. After "Put it back" the wording that made room is the
first entry.

- The rail's groups are buttons whose name starts with the group, as on the Results page:
  `"role=button:/^Subject/"`, `"role=button:/^Indicators/"`; one is open at a time.
- The preview is images of the pages (`"role=img:/^Page 1 of/"`), so its text is not in the
  accessibility tree: check the saved PDF.
- `"role=spinbutton:Amount (functional unit)"` takes the amount; scenarios to compare are tick boxes
  named by the scenario.

"New report" needs a process in the model. The page stays open once visited and follows the canvas: on a
model whose first process is created after the first visit, the button is enabled when the page is shown
again (the same holds for the short report's processes and scenarios):

```sh
node scripts/control-prism.mjs click "css=.navitem >> has-text=Report"
node scripts/control-prism.mjs wait disabled "role=button:New report"
node scripts/control-prism.mjs click "role=navigation:Pages >> role=button:Model"
node scripts/control-prism.mjs click "title=Add a new process to the model"
node scripts/control-prism.mjs type "label=Name" bottle --enter
node scripts/control-prism.mjs click "css=.navitem >> has-text=Report"
node scripts/control-prism.mjs wait enabled "role=button:New report"
```

A full report and an agent's jump to one of its chapters. Creating a report is free; it starts with the
standard chapters, all empty, and a model's second report is named like its first with " (2)" behind:

```sh
node scripts/control-prism.mjs click "css=.navitem >> has-text=Report"
node scripts/control-prism.mjs click "role=tab:Full reports (AI)"
node scripts/control-prism.mjs click "role=button:New report"
node scripts/control-prism.mjs wait value "role=combobox:Report" "/^rep-/"
node scripts/control-prism.mjs wait visible "role=button:Edit this chapter >> nth=0"
```

Locking a chapter takes its delete button away until it is unlocked again:

```sh
node scripts/control-prism.mjs click "role=button:/^Lock this chapter/ >> nth=0"
node scripts/control-prism.mjs wait disabled "role=button:Delete this chapter >> nth=0"
node scripts/control-prism.mjs click "role=button:Locked — click to unlock >> nth=0"
node scripts/control-prism.mjs wait enabled "role=button:Delete this chapter >> nth=0"
```

The agent's side needs the MCP server, switched on like a person does it:

```sh
node scripts/control-prism.mjs click "role=button:Settings"
node scripts/control-prism.mjs click "css=.modal-backdrop >> role=navigation >> role=button:AI"
node scripts/control-prism.mjs click "css=.modal-backdrop >> role=navigation >> role=button:/MCP$/"
node scripts/control-prism.mjs click "role=checkbox:Let external agents drive PrismLCA (MCP server)"
node scripts/control-prism.mjs wait visible "text~=Listening on"
node scripts/control-prism.mjs press Escape
```

The server's address and token are then in `mcp-endpoint.json` in the session's `userData` folder (`status`
names it). Any MCP client pointed there can call `report_read` with action="list", then `canvas_view` with
action="open_page", page="report" and chapter="Conclusions" from another page. What a person sees:

```sh
node scripts/control-prism.mjs click "css=.navitem >> has-text=Model"
#   … the client calls canvas_view action="open_page" page="report" chapter="Conclusions" …
node scripts/control-prism.mjs wait visible "role=tab:Full reports (AI)"
node scripts/control-prism.mjs wait count "css=.rsec-item.jumped" 1
node scripts/control-prism.mjs wait count "css=.rsec-item.jumped" 0
```

- The outlined row is there for about two and a half seconds: start the `wait count … 1` before the call,
  or it is over. The row's title is a text field, so `has-text=` does not find it by its name; the row's
  buttons carry the chapter's name (`"role=button:/^Reorder Conclusions/"`).
- A chapter is named by its title, its kind or its id. With two reports in the model, `report` has to say
  which; the tool's refusal lists them.

A change from outside (`report_edit`), with the switch "External agents may write report text" on as it
is at first. What a person sees while the client writes the chapter "Life cycle impact assessment" and
then, with another chapter open in the editor, changes it again:

```sh
#   … the client calls report_edit action="edit" chapter="lcia" with a text …
node scripts/control-prism.mjs wait text "css=.rsec-item:has(.rsec-by) >> css=.rsec-by" "/^Written by /"
node scripts/control-prism.mjs wait text "css=.rsec-item:has(.rsec-by) >> css=.rsec-stale" "New"
node scripts/control-prism.mjs click "role=button:Edit this chapter >> nth=3"
node scripts/control-prism.mjs type "role=textbox:Text" "typed and not stored yet"
#   … the client calls report_edit again with a replacement in "lcia" …
node scripts/control-prism.mjs wait text "css=.rsec-item:has(.rsec-by) >> css=.rsec-by" "/^Edited by /"
node scripts/control-prism.mjs wait value "role=textbox:Text" "typed and not stored yet"
node scripts/control-prism.mjs press Escape
node scripts/control-prism.mjs click "css=.rsec-item:has(.rsec-by) >> role=button:/^Edit this chapter/"
node scripts/control-prism.mjs wait text "css=.sheet-foot >> css=.meta" "/^Edited by /"
```

- The same call for the chapter that is open in the editor is refused to the client, and so is one for a
  chapter a writer is working on; neither shows anything in the window.
- With the switch off, a client that is already connected is refused at the call ("switched off"), and one
  that connects afterwards is not offered the tool at all — a client's tool list is fixed when it connects.
- In the approval mode "Ask before every change" (the "Show" button of the external agents bar, "Approval
  mode"), the call waits on a card that shows its replacements; the call list beneath shows sizes only
  ("34 → 25 characters"), in the row's tooltip.

The outline from outside (`report_outline`), same switch. What a person sees while the client adds a free
chapter, renames another and moves the new one, with a title half typed in the list — and then asks to
delete the chapter it has written meanwhile:

```sh
node scripts/control-prism.mjs type "role=textbox:Chapter title >> nth=13" "Typed and not stored"
#   … the client calls report_outline action="add" kind="prose" title="What the result rests on" after="contribution" …
node scripts/control-prism.mjs wait text "css=.rsec-item:has(.rsec-by) >> css=.rsec-by" "/^Added by /"
#   … the client calls report_outline action="rename" chapter="lcia" title="Results of the impact assessment",
#     then action="move" chapter="What the result rests on" before="contribution" …
node scripts/control-prism.mjs wait value "role=textbox:Chapter title >> nth=7" "Results of the impact assessment"
node scripts/control-prism.mjs wait value "role=textbox:Chapter title >> nth=8" "What the result rests on"
node scripts/control-prism.mjs wait value "role=textbox:Chapter title >> nth=13" "Typed and not stored"
#   … the client writes the chapter with report_edit, then calls report_outline action="delete" on it …
node scripts/control-prism.mjs wait visible "role=group:Approval request from an external agent"
node scripts/control-prism.mjs wait count "role=textbox:Chapter title" 16
node scripts/control-prism.mjs click "role=group:Approval request from an external agent >> role=button:Allow"
node scripts/control-prism.mjs wait count "role=textbox:Chapter title" 15
```

- The card reads "… wants to run report_outline with action delete — cannot be undone on chapter "…" of report
  "…"." and, beneath, "Deletes the chapter … with its text (96 characters). Reports keep no undo: what is
  deleted is gone." "Decline" leaves the chapter and the client is told not to ask again.
- With the approval mode "Ask only before deleting" there is no approval card; the same sentence arrives as a
  question card ("Delete" / "Cancel", then "Answer").
- action="remove" on an empty chapter the client added itself takes it out without a card. A locked chapter,
  and a chapter open in the editor, are refused before any card appears.
- The count of title fields is the count of chapters; the title page and the generated lists have none.

## Gotchas

- **The reference process starts on the model's first reference candidate,** which is not always the
  one the Results page uses: choose it.
- The indicator picker here has tick boxes, unlike the Results page's "+ …" buttons.
- Generating takes a few seconds; wait for "Save PDF" to become enabled, not on time.
- "Upload" in the title-page settings opens a file dialog: manual. Full reports' writing costs money:
  not driven.
- "Edit this chapter" is on every chapter row that carries text; `nth=1` is the Introduction of a new
  report (the executive summary is `nth=0`). The dialog is named after the chapter.
- A held draft's "Check & store" sits inside the text box's label, so its role name is the whole label:
  target it as `"role=dialog:Introduction >> css=button.btn.sm >> has-text=Check & store"`.
- "Revise" in the revise dialog starts a paid run (a writer's answer and at least one reading): not driven
  unless asked. Without a price — no OpenRouter key in the session — the dialog says the cost cannot be
  estimated instead of the estimate. A disabled "Revise…" names its reason in its `title`.
- A chapter a model wrote, and a held draft, cannot be made without a paid call. To prove the export
  refusal or a draft's refusal, prepare the chapter through the proposal endpoint (`window.prism.api` in
  `read`), or the draft in the window's draft cache followed by `restart`, and say that it was prepared.
