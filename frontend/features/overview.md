# Overview

The start page: the list of models in this workspace with its folders, the figures of the workspace, the
models opened last, the news card and the What's new panel. The workspace box at the foot of the
navigation sits on every page but is described here.

## Sub-features

- Models panel: "Find a model…" filters by name (and opens the folders that hold a match, on every level);
  folders ("Unsorted" holds the rest) fold open and shut, one path at a time: opening a folder shuts the
  ones beside it. The number on a folder counts its models with those in its subfolders. A folder lays out
  its first 60 models; the next ones appear as its list is scrolled towards the end, and a new search starts
  again at the top.
- Model cards are equally wide on every folder level; only the folder headings step in. The cards lie on a tinted
  block with a line at the left edge. Models that follow subfolders have the name of their folder repeated above
  them (`.ov-folder-under`).
- Folders go four levels deep. "Folder" under the list creates one, at the top level or in the folder chosen
  under "Create it in"; the "+" on a folder ("New subfolder", not on the fourth level) creates one inside it.
  Two folders beside each other cannot share a name; in different places they can, so fields that offer
  folders and the Last models card show the path ("Packaging / Bottles").
- A model moves by dragging its row onto a folder, or onto "Unsorted" to leave its folder. A folder moves,
  with everything in it, by dragging its heading onto another folder; the foot of the list ("Drop here: top
  level" while a subfolder is dragged) takes it back out. A shut folder opens when the pointer rests on it.
  A move into itself or a folder inside it, past the fourth level, or beside a folder of the same name is
  refused, with the reason under the folder it was dropped on.
- Deleting a folder always asks first and loses nothing: its subfolders and models move one level up; from a
  top folder, the models go back to "Unsorted". A subfolder whose name is taken there gets a number.
- A model row opens the model; its buttons are Model info, Duplicate model, Export model (a save
  dialog) and Delete model (with a confirmation that says it cannot be undone).
- When part of a model's data cannot follow a rename or a deletion (a locked file, a full disk), the model is
  renamed or deleted all the same, and a message says what stayed behind and how to put it right: under the
  name in Model info after a rename, in the page's error line after a deletion.
- The export dialog says that a localized dataset travels in full. When the model holds copies recognized by
  name, product and location, a note ("Localized datasets in this export") lists them with the database they
  came from; copies in My processes are listed only while that section is ticked.
- "Model" in the panel and in the toolbar opens the New model dialog: name, "Duplicate from", folder,
  goal and scope. Creating opens the new model on the Model page. Create stays disabled until there is a
  name; a name the backend refuses (one that exists, or one with a slash or a line break) keeps the dialog
  open with the reason under the fields, a name that would do, and everything typed. Every other character
  is fine in a model name, and a slash is fine in a workspace name. Duplicate model and New workspace work
  the same way; Restore under another name closes at once and comes back with the typed name and the reason
  if it is taken.
- Import: the download-icon "Model" button takes a `.prism` file or a PrismLCA workbook, "Processes"
  takes SimaPro, openLCA, GaBi, EcoSpold or ILCD — both start with a file dialog.
- Figures: models, background databases, My processes, elementary flows, LCIA indicators.
- Last models: the models opened most recently, with their folder and process count.
- Latest news loads only on "Load news from prismlca.com", or at every start when that is switched on
  under Settings → General. What's new lists every feature entry.
- Workspace box: switch workspace, "＋" for a new one (it starts at the setup sheet, or with background
  data copied from another workspace — [background.md](background.md)), back up and restore
  (file dialogs), delete the workspace you are in (with a confirmation).
- "Take the tour again" replays the welcome tour.

## How to get there

The app opens on the Overview; afterwards the "Overview" row in the navigation. The toolbar's "Model"
button and the workspace box are on every page.

## Driving it with control-prism

Create a model with a goal, find it, and see its row:

```sh
node scripts/control-prism.mjs click "css=button.ov-wide"
node scripts/control-prism.mjs type "label=Model name (e.g. pet-bottle-2025)" bottle
node scripts/control-prism.mjs type "label=Goal (optional — the AI assistant reads this as its brief)" "One bottle"
node scripts/control-prism.mjs click "css=.modal-backdrop >> role=button:Create"
node scripts/control-prism.mjs wait hidden "css=.modal-backdrop"
node scripts/control-prism.mjs click "css=.navitem >> has-text=Overview"
node scripts/control-prism.mjs click "role=button:Expand"
node scripts/control-prism.mjs type "placeholder=Find a model…" bot
node scripts/control-prism.mjs wait visible "css=aside >> nth=1 >> role=button:/^bottle Model info/"
node scripts/control-prism.mjs type "placeholder=Find a model…" ""
```

The process counts follow the model: a process added on the canvas is counted on the Overview at once
(deleting it, or undoing that, counts down and up again; "Move to library" moves it from the model's
count to "My processes"):

```sh
node scripts/control-prism.mjs click "css=aside >> nth=1 >> role=button:/^bottle Model info/"
node scripts/control-prism.mjs click "title=Add a new process to the model"
node scripts/control-prism.mjs type "label=Name" bottle --enter
node scripts/control-prism.mjs wait visible "css=.react-flow__node >> has-text=bottle"
node scripts/control-prism.mjs click "css=.navitem >> has-text=Overview"
node scripts/control-prism.mjs wait visible "css=aside >> nth=1 >> role=button:/^bottle .*1 foreground process$/"
node scripts/control-prism.mjs wait visible "role=region:Last models >> role=button:/^bottle.*1 process/"
```

A folder, a duplicate, deleting the duplicate (Cancel first), and filing the model into the folder:

```sh
node scripts/control-prism.mjs click "title=New folder — group the models by what they are for"
node scripts/control-prism.mjs type "placeholder=Folder name…" Packaging --enter
node scripts/control-prism.mjs wait visible "css=aside >> nth=1 >> text=Packaging"
node scripts/control-prism.mjs click "css=aside >> nth=1 >> role=button:/^bottle Model info/ >> role=button:Duplicate model"
node scripts/control-prism.mjs click "css=.modal-backdrop >> role=button:Duplicate"
node scripts/control-prism.mjs wait visible "css=aside >> nth=1 >> text=/^bottle \(copy\)$/" --timeout 60000
node scripts/control-prism.mjs click "css=aside >> nth=1 >> role=button:/^bottle \(copy\)/ >> role=button:Delete model"
node scripts/control-prism.mjs click "css=.modal-backdrop >> role=button:Cancel"
node scripts/control-prism.mjs click "css=aside >> nth=1 >> role=button:/^bottle \(copy\)/ >> role=button:Delete model"
node scripts/control-prism.mjs click "css=.modal-backdrop >> role=button:Delete"
node scripts/control-prism.mjs wait hidden "css=aside >> nth=1 >> text=/^bottle \(copy\)$/" --timeout 60000
node scripts/control-prism.mjs drag "css=.ov-folder.loose .ov-model >> has-text=bottle" "css=.ov-folder >> has-text=Packaging"
node scripts/control-prism.mjs wait text "css=.ov-folder >> has-text=Packaging >> css=.ov-folder-count" 1 --exact
```

Subfolders: one by the "+", one by the field, the model into it, a refused move, and the folder in the middle
deleted, which leaves its model one level up:

```sh
node scripts/control-prism.mjs hover "css=.ov-folder-h >> has-text=Packaging"
node scripts/control-prism.mjs click "css=.ov-folder-h >> has-text=Packaging >> role=button:New subfolder"
node scripts/control-prism.mjs type "placeholder=Subfolder name…" Glass --enter
node scripts/control-prism.mjs wait visible "css=.ov-folder-h >> has-text=Glass"
node scripts/control-prism.mjs click "title=New folder — group the models by what they are for"
node scripts/control-prism.mjs type "placeholder=Folder name…" Returnable
node scripts/control-prism.mjs select "Create it in" "Packaging / Glass"
node scripts/control-prism.mjs click "role=button:Create"
node scripts/control-prism.mjs wait visible "css=.ov-folder-h >> has-text=Returnable"
node scripts/control-prism.mjs drag "css=.ov-model[draggable] >> has-text=bottle" "css=.ov-folder-h >> has-text=Glass"
node scripts/control-prism.mjs wait text "css=.ov-folder-h >> has-text=Glass >> css=.ov-folder-count" 1 --exact
node scripts/control-prism.mjs drag "css=.ov-folder-h >> has-text=Packaging" "css=.ov-folder-h >> has-text=Glass"
node scripts/control-prism.mjs wait text "css=.ov-folder-err" "cannot be moved into a folder inside it"
node scripts/control-prism.mjs hover "css=.ov-folder-h >> has-text=Glass"
node scripts/control-prism.mjs click "css=.ov-folder-h >> has-text=Glass >> role=button:Delete folder"
node scripts/control-prism.mjs click "css=.modal-backdrop >> role=button:Delete folder"
node scripts/control-prism.mjs wait hidden "css=.ov-folder-h >> has-text=Glass"
node scripts/control-prism.mjs wait text "css=.ov-folder-h >> has-text=Packaging >> css=.ov-folder-count" 1 --exact
node scripts/control-prism.mjs drag "css=.ov-folder-h >> has-text=Returnable" "title=New folder — group the models by what they are for"
node scripts/control-prism.mjs click "css=.ov-folder-h >> has-text=Packaging"
node scripts/control-prism.mjs wait visible "css=.ov-folder-h >> has-text=Returnable"
```

Model info from a model row is an undo step like the one from the Model page: once the sheet closes, the
toolbar's Undo names the edit, and Undo takes back that edit:

```sh
node scripts/control-prism.mjs click "css=aside >> nth=1 >> role=button:/^bottle Model info/ >> role=button:Model info"
node scripts/control-prism.mjs type "role=textbox:Reference year" 2025 --commit
node scripts/control-prism.mjs press Escape
node scripts/control-prism.mjs wait attr "role=button:Undo" title "/reference_year/"
node scripts/control-prism.mjs click "role=button:Undo"
node scripts/control-prism.mjs click "css=aside >> nth=1 >> role=button:/^bottle Model info/ >> role=button:Model info"
node scripts/control-prism.mjs wait value "role=textbox:Reference year" ""
node scripts/control-prism.mjs press Escape
```

A second workspace, and back:

```sh
node scripts/control-prism.mjs click "New workspace"
node scripts/control-prism.mjs type "label=Workspace name (e.g. ecoinvent-3.11 for a second release)" second --enter
node scripts/control-prism.mjs wait visible "role=heading:Bring your background data" --timeout 120000
node scripts/control-prism.mjs select "role=combobox:/^Switch workspace/" Main
node scripts/control-prism.mjs wait app-ready --timeout 120000
```

- Three buttons say "Model": the toolbar's and the panel's create (title "Create another model, or
  duplicate an existing one" — the panel's is `"css=button.ov-wide"`), the import is
  `"title=Import a model from a .prism file or from the spreadsheet PrismLCA exports"`.
- A model row is one button named by everything in it ("bottle Model info Duplicate model … 1
  foreground process"); scope its own buttons inside it, as above. The Last models card's rows are
  buttons too: `"role=region:Last models >> role=button:/^bottle/"`.
- A folder's "New subfolder", "Rename folder" and "Delete folder" show only while the pointer is over its
  heading (`"css=.ov-folder-h >> has-text=…"`): `hover` the heading first. A folder's `.ov-folder` holds its
  subfolders' too, so aim at the heading. Rename opens a text field with "Rename the folder" (✓) and "Discard the
  new name" (✕).
- Workspace box: `"New workspace"`, `"Delete workspace"`, `"Back up this workspace"`,
  `"Restore a workspace backup"`, and the switcher `"role=combobox:/^Switch workspace/"`.

## Gotchas

- **A filled Goal or Scope field is no longer found by its label:** once it holds text, the label's
  name includes that text. Target them as `"css=.modal-backdrop textarea >> nth=0"` (Goal) and
  `nth=1` (Scope).
- **A model far down a long folder is not on the page yet:** past the first 60 rows a row exists only
  once the list has been scrolled near it. Find it with "Find a model…" rather than waiting for its row.
- **A search hides every folder without a match,** a new empty one included: clear "Find a model…"
  before looking for a folder.
- **The tour has no way out but Finish:** no close button, no Escape (on purpose). Ten cards — click
  `"role=dialog:Welcome to PrismLCA >> role=button:Next"` nine times, then Finish. Its "Load news …
  at every start" switch is a network switch: leave it alone unless the session is sealed.
- **Deleting the workspace you are in opens another one:** the first with data, as at start-up; with
  data nowhere, another workspace of yours; Brightway's empty "default" (with the setup sheet) only
  when no other workspace is left. Check the switcher for where you landed.
- Handbook, GitHub, Open in browser, Subscribe, the lead developer's name and "Check for updates" open a
  browser or go online; "Load news from prismlca.com" goes online. A sealed session (`launch --sealed`)
  refuses them and lists them under `refused`. Export model, Import, Back up and
  Restore open native file dialogs: manual.
