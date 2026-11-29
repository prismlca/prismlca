# Report

The Report page has two tabs. "Full reports (AI)" are stored reports whose chapters the AI writer drafts;
"Short reports (w/o AI)" are built from the model's data alone, every time, and are not stored. This page
maps the short report and what a full report offers without a model; having a chapter written costs
money and is not driven in a check.

## Sub-features

- Short report: title and language; subject (reference process, amount of the functional unit, scenarios
  to compare with); indicators (a family chooser and tick boxes); breakdown and charts; contents (which
  chapters); appearance (theme and palette).
- "Generate" typesets it into a preview with page navigation and zoom; "Save PDF" writes the file.
- Full reports: create, delete, update data, export sources, preview, render PDF — the chapters
  themselves are written by the AI writer.
- A chapter's text can also be typed by hand in its editor ("Edit this chapter"); it is saved when the
  text box loses the focus. Every change keeps the wording it replaces: "Earlier wording" in the editor
  lists the last ten with who made each and when, compares the one picked with the present text, and
  "Put it back" restores it.
- A text the check refused is held as a draft in the chapter editor ("Check & store", "Discard draft").
  A draft written against an earlier wording of the chapter is refused, and the note under it says so.
- "Render PDF" and "Export sources" ask before exporting while chapters a model wrote wait for
  "Approve report"; "Export anyway" exports with "Draft" on every page.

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

The picker (`"role=combobox:Earlier wording"`) appears from the second earlier wording on; with one, the
dialog names it in a line above the comparison. After "Put it back" the wording that made room is the
first entry.

- The rail's groups are buttons whose name starts with the group, as on the Results page:
  `"role=button:/^Subject/"`, `"role=button:/^Indicators/"`; one is open at a time.
- The preview is images of the pages (`"role=img:/^Page 1 of/"`), so its text is not in the
  accessibility tree: check the saved PDF.
- `"role=spinbutton:Amount (functional unit)"` takes the amount; scenarios to compare are tick boxes
  named by the scenario.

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
- A chapter a model wrote, and a held draft, cannot be made without a paid call. To prove the export
  refusal or a draft's refusal, prepare the chapter through the proposal endpoint (`window.prism.api` in
  `read`), or the draft in the window's draft cache followed by `restart`, and say that it was prepared.
