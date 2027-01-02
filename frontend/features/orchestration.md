# Orchestration

The Orchestration page (experimental, behind a switch): portfolios of a workspace — a product list imported
from Excel or CSV, its tree of categories and product families, the classification of its products, and the
profile and fixed rules its products will be modelled by, and the knowledge its batch runs gathered. "Build
models" starts a batch run that builds a model for each chosen product without anyone at the window; a work
order changes many existing models at once, and "Restore" puts one back from its backup. Nothing else on this
page writes a model.

## Sub-features

- The switch: Settings → General → Experimental, "Orchestration mode" (off at first). The Experimental
  section shows once it is unlocked, and from then on stays; with the mode already on it shows. On, the
  navigation gets an "Orchestration" row below the study pages; it opens without a model. Off, the row
  goes, a page that was open says it is switched off, and a classification run stops before its next
  request.
  "Remove…" next to "Orchestration data of this workspace" (shown while there is some) deletes
  `prism_meta/orchestration/` after a confirmation, nothing else. Above it the line "Orchestration data: …"
  says what the data takes (backups, product lists, records and, of those, saved versions) with "Free … MB" (or "Nothing to free"), which
  deletes what the keeping rules let go: backups older than 30 days that are not their model's newest,
  originals of older deliveries, uploads never imported; never a backup of a run that has not ended, so it
  works during a run. Below it a note says the data belongs to the workspace and moves with it: back up the
  workspace in the workspace box, restore the backup on the other computer, then switch the mode on there and
  enter the AI provider keys (both stay with each computer). The General page's Reset switches the mode off and keeps the data. Neither the switch
  nor "Remove…" changes a model.
  "Product photos from the web" (shown while the mode is on, off at first) allows the Products tab to fetch
  photos; switched off, a fetch in flight stops and
  AI workers get no photo. On, a worker gets the saved photo of its product beside the briefing. The storage line names what saved photos take.
- Portfolios: "Create a portfolio" on the empty page, later "Portfolio" (plus); the "Portfolio" dropdown,
  "Rename portfolio", "Delete portfolio" (with a confirmation). Names are unique per workspace.
- Products tab: the source line ("Import product list", later "Import update"); the classification bar (counts
  per state, "Propose families for N · model · about $x", Stop while it runs, "Confirm all proposals", which marks
  every proposal of the portfolio as confirmed — a proposed family is in use either way); the
  "Product tree" ("All products", categories, families in italics, "Without a place"; "New node", "Rename
  node" or a double-click, "Remove node" for empty nodes); the "Products" table with "Search products",
  "Classification state", "Missing only", "Pilots only" (products whose model was built as the pilot of its family;
  "Select all n matching" takes just these) and, while there are any, "New name or category (n)" — products whose
  name or category a delivery changed since their family was set, marked "check" beside the family with what the
  product was then; setting a family or "Confirm" on the ticked products settles it, "Confirm all proposals" does
  not —; a model built as its family's pilot has the mark "Pilot" beside the product's name, here, in the review
  queue and in "Results per product" (which family, which run and why in its title; followers, products without a
  family and saved versions have none; it stays when a work order maintains the model, and goes when a later run
  builds the model as a follower); ticking rows shows the "Selected products" bar ("Move to node",
  "Family" + "Set family", "Confirm", "Unclassifiable", "Back to pending", "Build models"; with every row of a
  page ticked — "Select all products on this page" — "Select all N matching" ticks the matches on every page);
  a row opens the "Product" panel (data with the column each value came from — and, for a value that reads two
  ways, "read with a decimal comma" or "… point" —, and below it each cell that was empty or could not be read,
  with what it said — "<field> (not read)" when another column filled the field —, family and why — a reason that
  points at another product of the list names it by its key —, deliveries). The
  table's "Model" column says where a product's model stands ("Being built", "Ready for review", "Accepted",
  "Outdated", with what changed in its title). Long lists come in pages, here and in every other table of the
  page: `"role=navigation:/^Pages of /"` with "x–y of N products", "Previous page of products" and "Next
  page of products" (the noun is what the table lists: "targets", "entries", a review group's name).
- Product photos, on the Products tab when a list gave addresses: the line "Product photos" ("N photos not fetched
  yet", how many failed before, how many have no https address), "Fetch N photos…" → the question "Fetch product
  photos?" with every server ("Fetch from <server>", all ticked), then "Fetch N photos"; "Stop" while it runs, the
  outcome below, and "Why photos failed" with the reason per product. With the switch off the line says so and has
  no button. The product's panel shows the saved photo ("Photo of <name>") with its server and date, and says when a
  newer address waits or failed.
- Work orders tab ("Work orders", region "Work orders"): "New work order", "Check against newer knowledge"; the list ("Work order list", each
  "Open the work order <title>", with its state and how many targets) beside the open order. The open order:
  "Work order title"; "Which products" with "Describe the products in words" + "Propose a filter · model ·
  about $x" (asks the chat model, checked by a preview first; the label names the model and the estimate) and the "Filter" itself, below it "What the filter selects" (how
  many match, do not, cannot be decided — with why for the first five — and the first matches; "Comparing
  models with their current state: N still to go…" while the models' index is brought up to date, the count
  follows by itself); "What should change" with "The change in words", "Propose a plan · model · about $x", "Ambiguous targets"
  ("wait for my decision" or "go to the AI worker"), "No plan: every target to the AI worker", the "Plan" as
  sentences ("Remove step n") and "Edit the plan as JSON" ("Plan as JSON", "Check and use", "Close"). "Dry
  run" fills the "Targets" table (product, model, the verdict — "Would change", "Already as planned", "Nothing
  matches", "Needs a decision" — "Goes to the AI worker" where the order hands those to it —, "No model yet" — with
  every step from what to what; "Which targets" filters by
  verdict or result, "Search targets" by product or model) and writes nothing; "Start" (only for a dry run of
  the filter and plan as they are now) runs exactly those targets as a batch run — when some go to an AI worker
  it first asks "Start “<title>”?": how many targets go to the AI worker and with which model, how many follow
  the plan at no cost, the money as "Build models" says it, and what goes to which provider; "Start" in that
  dialog starts it, and an order whose targets all follow the plan starts at once; "Cancel" (asks first) puts a
  draft away. A target that needs a decision offers "Candidate for <product>" + "Use this candidate for
  <product>", "Hand <product> to the AI worker" and "Skip <product>". Once started: each target's result
  ("Changed", "Unchanged", "Skipped", "Needs a decision", "Failed", the lead indicator before → after),
  "Restore the model of <product>" (asks first) for a changed or failed one ("Backup expired." once the
  keeping time removed it), "Run the answered targets" for decisions answered after the run (asks first like
  Start when one goes to the AI worker), "Open in Runs". Where its AI workers wrote or corrected knowledge entries,
  region "Shared knowledge changed" lists them ("new" or "corrected to v2", the reason, how many models outside the
  order were built on the earlier version, "changed again since"); "Open knowledge entry K-…" there opens the entry on
  the Knowledge tab.
  An import that changes products with a model proposes a draft "Product data updated" here (no plan: the AI
  worker updates each model to the new data), and their models ready for review or accepted turn "Outdated"
  ("The product data changed: volume."). While some of those products have a new name or category and still the
  family set before, the draft says how many ("Families to check"), as does each such model under "Outdated" in
  the review queue. The run board shows a work order target's result as a chip
  beside its state.
  "Check against newer knowledge" opens the draft "Newer knowledge" (the one that waits, or a new one; the label
  "newer knowledge") and runs its dry run: the filter `unchecked_knowledge` selects the published models with
  knowledge entries they have not seen yet, in place of "What should change" region "What the AI worker does" says
  what happens, and each target lists "Knowledge entries to check" ("K-0012 (v1) Cap material"). Entries sorted out
  for a model's family are not among them: "<n> entries are not checked in some models" opens the list "Entries not
  checked", each with its families and "Check K-… in these families after all", which runs the dry run again. While
  entries are not sorted yet, the group "Sort knowledge by family" stands above it (Knowledge tab). After the dry run
  the group "Pre-check" offers "Pre-check with AI…": the click asks first ("Pre-check <n> models with AI?", with the
  model, the provider and about what it costs), "Pre-check" sends one request per model ("Pre-checking… 3 of 39",
  "Stop the pre-check"; Dry run and Start wait). Then each entry says "Pre-check: would change the model", "already
  followed", "does not apply" or "unclear", with the reason; the group counts the models with nothing to change, and
  "Which targets" filters by it ("Pre-check: nothing to change (n)"). It is advice until "Leave <n> models out"
  is clicked: then those targets are "Left out" ("No AI worker: the pre-check found nothing to change.") and Start gives them no AI
  worker (result "Skipped") and counts their entries as seen by the pre-check. Once every model is checked, "Update the <n>
  affected models…" does both in one: it leaves those out and asks to start the AI worker on the rest; cancelling the
  question puts them back. "Check all again" and, per target,
  "Check <product> after all" take it back before the start; a new dry run keeps it. A verdict, and what was left out
  on its word, goes when the model, its product data, its family or the entry changes. Start asks like
  any order whose targets go to the AI worker. After the run each target's result lists "What the AI worker
  answered" per entry ("applied", "already followed", "does not apply", "unclear, still open", "unclear, contradicts K-…", with the reason). A
  batch run that builds models proposes this draft when it ends and an entry is open for one of its portfolio's
  models; the profile without the knowledge base as a source refuses it.
- "Build models" first asks, each subject in a paragraph of its own: how many products are built at a time, each product's cap (named as the default
  where the profile leaves it at 0, and a follower's as a pilot's where it has none of its own), the budget, and
  how far over its budget the run can end at most ("At worst it ends $x over its budget, as long as no
  request costs more than $y"), and which pilots it builds first ("It builds one pilot first (…) and then
  waits for you", the rest built family by family once a family's pilot is released; where the profile releases pilots
  automatically "… and does not wait for you", with what then still holds the spending; or, when every product
  follows a family released before, that it is built from what that settled),
  where its models are found ("filed in the portfolio’s folder on the Overview, in
  subfolders that follow its tree"), what the literature
  research before the pilots is told for each family and is expected to cost (where the profile asks for it),
  and what goes to which provider ("What goes to <provider>: …"); "Build models" in that dialog starts it.
  Selected products the run does not take are counted there ("… left out").
- "Choose the pilots yourself" in that dialog opens "Pilots of this run": per family ("Pilots of <family>") its
  pilots in the order they are built, each with "Swap <product>" and, while the family keeps another (or the profile
  builds none), "Take out <product>"; "Add a pilot to <family>" (three at most); a changed family shows "Back to the
  suggestion for <family>". Swap and add open a field that finds the family's products by name or key. The text above
  follows each change ("Why this one: Chosen by you."), and "Build models" waits until it does. The choice holds for
  this run only. When the run would build other products or pilots by then than the dialog says, the start is refused
  ("What this run would build has changed since you were asked"). From six families on there is "Find a family or product". Families released before and products
  without a family are not listed: there is nothing to choose.
- Every model a batch run creates is filed in the portfolio's folder of the Overview's model list, in subfolders
  that follow the product tree (category, families below). The folder is made with the portfolio's name when the
  run creates the portfolio's first model; models built for the portfolio before and filed nowhere go in at that
  moment too. Only a node with a model gets a folder. Folders go four levels deep, the portfolio's counted (fewer
  below it when it sits inside another folder); what lies deeper in the tree goes into the last folder that fits,
  and a product without a place into the portfolio's folder itself. They are ordinary folders: renamed or moved,
  each is still the one; a model moved out stays out; a deleted one (its models stay) is made again when a model
  needs it, with the folders its deletion left a level up. Without a noted one, only a top-level folder of the portfolio's name is taken for the portfolio's.
- "Sort into folders" in the source line does the same for models that exist, and follows what changed in the tree
  since. It asks first ("Sort n models into folders?") with what it makes, renames and removes. It moves models that
  are unsorted or anywhere in the portfolio's folder; "n models you moved to other folders stay there". A renamed
  node's folder takes the new name unless a person named it; a folder it made and that is empty goes. With nothing
  to do it says so instead of asking.
- The batch run strip ("Batch run", above the tree): the run working now, else the latest paused one,
  else the latest, with its state, products finished, money spent; "Pause batch run" while it works,
  "Resume batch run" when it is paused ("Review the pilots" instead when its pilots wait for their
  release), "Open run board" opens the Runs tab. When the profile or the fixed rules changed since the run
  started (a budget or cap does not count), Resume asks first, "Resume on the old profile?" (or "… rules?",
  "… profile and rules?"): every model it builds from then on would be Outdated. "Cancel and build anew"
  cancels what it has left and asks for a new run over those products (the "Build models" dialog); "Resume
  anyway" resumes; for a work order's run the first choice is "Cancel remaining".
- Runs tab ("Run board"), one card per part: the head with "Batch run shown" (more than one run), the state
  ("Working", "Pausing", "Stopping", "Paused" with the reason it waits) and its figures as tiles: "Run
  progress" (finished of all, with a bar and the counts working, needing you and waiting), "Run cost" (spent,
  of the budget, held back, at most how much over; else what is left), "Pilots" (how many in how many
  families, how far built or released, and how many wait for you; only for a run with pilots) and "Products at a time" (fewer after the
  provider was overloaded); "Pause batch run" (no new attempt, the ones in flight end with their checks),
  "Stop batch run now", "Cancel the rest of the batch run" (asks first), "Resume batch run" (asks first like
  the strip's when the profile or rules changed since the run started). "Products being
  built" ("Being built now") is a table of the products in hand with step, time and cost: "Open the chat of
  <product>" opens the model with the worker's chat (its first message, the run's assignment, is closed to "The
  worker's assignment" and opens to its parts under headings), "Take over <product>" (asks first) stops that product
  and hands its model to you while the others go on. "Batch health" shows "Checks that failed" repeatedly,
  "Open questions" many products ask and "Cost per part of a turn", three tables side by side. "Products of
  the batch run" lists every product (role — "Pilot", "Follower" or "Follower, copy", why in its title —,
  state, model, attempts, cost, note) with "Open the chat of …" and "Take over …", and "Try <product> again" on one
  that stopped before any attempt (its model could not be made; attempts 0): the run takes it again, a paused run
  after Resume, and once the run has ended it asks for a new run over that product; in pages, with "Which
  products of the run" ("All", "Working", "Need you", "Waiting", "Finished", "Taken over or cancelled") and
  "Search the run's products".
- Pilot release ("Pilot release" on the run board, while a run waits with "Pilots built" instead of
  Resume): above the table, once for the run, "Doubts about the run settings" — what the pilots' reviewers
  doubted about the settings themselves, one row per setting ("Doubts about Goal", "doubted in 25 of 27
  pilots") that opens to each pilot's words, "Doubts tied to no setting" for those the reviewer tagged with
  none, and "Pilots whose review was not read" by name and why (never counted as without doubts); when every
  review was read and none doubted a setting, one line says so. Then the table "Families and their pilots",
  one row group per family ("Family Shampoo") with the pilots' review lights (their priority), their own
  scores, the pilots' cost, the followers and what they are expected to cost, how many knowledge entries the pilots wrote, and "Release <family>", "Revise
  <family>" or "Leave out <family>". "Pilots of <family>" (or a click on the row) opens the family: its pilots ("Open the pilot
  <product>", light, own score, cost, the summary cut to two lines with "Show all of the summary of
  <product>", its result per kg, l, m², m or counted unit with how it stands against the family's references, shown
  and never holding a release back; the family's literature range above them), "Knowledge from the pilots of
  <family>" (a table; an entry the pilot's reviewer objected to says so, "Reviewer’s objection to K-…") and "Playbook for <family>" (optional,
  becomes the family's knowledge entry). "Revise <family>" opens the family with "What should change in <product>" at
  each pilot ("Pilot <product>"): the pilots with a text go back to their workers, who change the same model, and the
  family waits again once they are done, with "You asked: …" at the pilot and nothing chosen beforehand. A pilot whose
  knowledge entries were corrected or withdrawn goes back without a text too ("Bring <product> up to date", ticked).
  "Revise <family>" is off, with the reason as its title, when no pilot can go back (no model, taken over, waiting for a
  decision, or the profile, rules or product data changed since the run started). "Revision cost" in the bar says how
  many go back and the new cap each has; the button then reads "Release <n> families, revise <n> pilots and go on". A
  family whose pilots have a red light starts open; "Open all
  families" opens the rest. The bar at the card's bottom stays in sight while the families scroll:
  "Followers forecast" says what the followers of the released families are expected to cost and at most;
  "Release <n> families and go on" (named by its text, "Leave all out and finish" when every family is left
  out) lets the run go on with the released ones and cancels the followers of the others. When the profile or
  rules changed since the run started it asks first, "Release on the old profile?", with "Release anyway" and
  "Cancel and build anew" (new pilots too; playbooks written here are not kept).
- A run whose profile releases pilots automatically ("Release pilots") lets a family go on by itself as soon as all its
  pilots are built, checked and not Outdated; what their AI review found holds nothing back. A family with a pilot that
  failed, was put off, waits for a decision, was taken over or is Outdated, that scores itself 30 of 100 or less, or whose
  result is five times or more off a reference value (supplier value, anchor, literature range) waits for you while the others go on: "Pilot
  release" then lists only such families, also while the run works, each with "Waits: <product> – <why>". Nothing is
  chosen there beforehand ("Choose what to release" is off until you choose); a family whose pilot you sent back with a
  text shows "Being revised" and then waits for you though everything passed, one only brought up to date goes on by
  itself; "Release <n> families" lets them join the
  run, "Leave out <n> families" cancels their followers, and a family you do not choose goes on waiting. Paused for
  another reason, the run keeps "Resume batch run"; only when nothing but these families is left it waits with "Pilots
  built". Below, "Released automatically" (table "Families released automatically") lists the families it let go, those
  with a blocking finding in a pilot first ("Open the pilot <product>", own score, the findings), the first 20 and "Show
  all <n> families".
- While a run works, each model it builds has its chat driven by the run (see chat.md: "Take over"). Those
  chats put no "Assistant finished in …" row above the views; a chat taken over does again.
- Review queue tab ("Review queue (n)": models waiting for review, decisions to answer, pilots to release, delivered
  values nobody has judged):
  "Review thresholds" ("Yellow from", "Red from"; a value applies when its field is left, and outdates no
  model); "Accept selected (n)" and "Accept all green (n)" (asks first, "Accept n" — for one green model
  "Accept the one green model?" and "Accept"; a long list says
  "Accepting… x of n checked" while it goes); each accepting says how many were accepted and why each other
  one was not (changed since it was published, no longer green). Its groups are regions: "Pilots to release"
  ("Review the pilots" opens the run board), "Decisions" (each a group "Decision D-1" with what waits, the
  options as buttons, "Answer to D-1", "Save the answer to D-1 as knowledge", "Answer D-1"; a report of
  products in the wrong family is a group "Family report D-1" instead, with each worker's reason, "Move D-1 to
  <family>", "Other family for D-1" with "Move D-1 to the other family", and "Keep D-1 in <family>"; where a waiting worker takes a delivered value for
  wrong, "Answer D-1" stays off until each such value is judged: "Wrong: the volume of <product>" with "Right value
  for the volume of <product>", "Right as delivered: …" or "Not sure: …"), "Delivered values in doubt" (all of
  the portfolio with the same three buttons, which count at once here — one an open decision asks about names that
  decision instead —, and "Export the values to correct as XLSX" /
  "… as CSV" for whoever keeps the product data; the product data themselves never change here), "Needs a look"
  (red, and products the checks gave up on — such a row says it cannot be accepted as it stands and how to try
  again; "confident but odd" when the worker trusted it), "Confident but
  odd", "Off their references" (models off their anchor, supplier value or literature range, furthest first),
  "Sample" (a fixed draw per family, its best seller where the list has sales figures, marked "best seller", and green ones the worker doubted), "Other yellow
  models", "Deferred", "Outdated" — each 50 rows a page; "Back without a run" comes first when a model waits
  there. "Outdated" has "Back to review…" (not while each of its models needs a run), each of its rows "Back to
  review" where it needs no run, else "Only a new run brings it back to review: …" — or, while a run that has
  not ended holds it, that it can go back once that run finishes or is cancelled (see the gotchas). A product's row: the priority in its colour, "Why
  <product> has its priority" (opens the reasons, "Why this priority": a reason that counts open findings or
  assumptions lists them under it, a list named after the reason — "Review findings left open" (each with its
  grade, "F1 · Blocking", heaviest first; "Worth a look" and "Run settings" are listed but add no points),
  "Assumptions", each labelled with how far its plausible range moves the lead result ("moves it up to 3%", the range
  beside it) or, without a calculated range, with its input's share of it); above them "The worker's concerns",
  below them the worker's summary, in its own words, and "Points the worker left open"), the lead result, the
  worker's own score with the mark of its concerns (see the product table), "Open the model
  <product>", "Accept <product>", "Select <product> for accepting".
- Results tab: tiles ("Products with a result", "Models" by state, "Review priority" by light), then the chart
  "Results by family": one dot per product, the family's median as a line and its literature range where it has one, families
  by name; the indicator and the basis (per piece as built, per kg …) are chosen over it, a click on a dot opens the
  model, and the button beside them saves the picture as PNG. Then "Spread per family" (median, lowest and highest of the lead indicator, per piece as built,
  per kg, per l and "Per other unit" — per m² or m where the data declare the content as an area or a length,
  per wash load or piece where they declare it only as a count, one spread per unit; a model whose delivered quantity
  is confirmed wrong is in none of these, and its family says "<n> not per kg, l or other unit") and "Results per product" (each indicator; a product without a result says why; 100
  products a page, flowing with the page rather than scrolling inside it, "Search results" by name, "Family"
  with "Every family"), "Export layout" ("One row per
  product and indicator" or "One row per product", a column per indicator — refused, with the long layout as the
  way out, while one indicator's values come in two units), "Export XLSX" and "Export CSV" (always every product,
  with the supplier value's columns). "Results per product" has a "Supplier value" column, coloured by how the
  model stands against it. Between the two, "Reference values" ("Reference values per family": each family's
  literature range per basis with its studies — a click opens one —, what the search asked, its cost, and its
  anchors, resting ones with why; the hint when the family as a whole lies off its anchors), "Portfolio anchor
  tolerance", "Research missing literature ranges" and "Research <family>" ("Research <family> again" once it was): each first shows the "Research
  preview" (what the search is told for each family, never a brand or product name, the families left out with
  why, and the expected cost), and only "Start the research" sends anything.
- Assortment tab: the footprint of everything sold — units sold times the result per piece — or, with "One of each"
  instead of "Units sold", of one piece of every product; without units sold it opens on "One of each". "Where the
  footprint comes from" draws the tree below the open node as a "Treemap" or a "Sunburst" (a click on a category or
  family opens it; the button beside them saves a PNG), "Largest products" lists the heaviest with their share and the running
  total, and "Footprint against revenue" sets both shares side by side over the products that have both. "Indicator" (the lead
  one first), the tiles "Footprint of the units sold", "Products in the sum", "Per revenue" and "Per kg or l sold", what is
  left out and why, and the file, column and day the units come from. "Contributions": the nodes of the product tree
  below the open one, the largest first, each with "Open <node>"; "Place in the assortment" leads back up. "Products
  here": the products placed directly in the open node, 100 a page, each with its units, its result per unit sold, or
  why it is not in the sum; "size in doubt" instead of a ratio where the delivered quantity is confirmed wrong. "Export XLSX" and "Export CSV" hold sales figures, which the results export never does.
  Without a delivery that has a "Units sold" column the tab counts one of each and says how to bring one in.
- Versions tab ("Versions"): the whole portfolio kept under a name, saved by hand only. "Save version …" (off until a
  model is finished) asks for "Version name" (suggested: the next number with the year, "v2_2026") and "Version note",
  says how many finished models it keeps, and shows how many are read while it saves; until then nothing in the workspace
  can be changed. "Saved versions": name with note, saved, products, models, size (what deleting it gives back), each with
  "Open version <name>", "Compare version <name>", "Rename version <name>" and "Delete version <name>" (asks first).
  Open ("Version <name>") shows the portfolio as it was, under a strip that says so: "Products of the version" with
  "Search the version" and "Family in the version", each with "Open <product> as it was" — results and what they were
  calculated for, product data, assumptions, knowledge entries, and "Model as it was": every process with its exchanges
  and formulas, the processes of other changeable databases it reached, the parameters. There "Open as a copy"
  ("Name of the copy", suggested "<model> (<version>)", then "Open copy") makes a new model with the content and amounts
  of then, bound to no product, and opens it on the canvas; the version and the model of today stay as they are. It is
  refused, with the dataset named, when one the model draws on is gone. "All products" and "All versions" lead back. Compare ("Compare versions"): "Version to compare", "Compare with" (Today or another version),
  "What changed" in numbers, "Differences per product" (changed data, model, state, background, each indicator before →
  after), "Search the comparison", "Show products without a change too"; "Read today again" reads today's side anew.
- "Version reminder": one line with "Save version …" in the import's preview and above a work order's Start, only while
  the portfolio has finished models and one changed since the last version. It stops nothing.
- The product table's "Review" column shows the priority in its colour, "Own score" the worker's, with a mark where
  the worker named concerns: up to four sentences the person who decides should know ("2 concerns of the worker
  about <product>", "A concern of the worker about <product>" for one). Hovering or focusing the mark shows them,
  Escape closes them, a click opens the product. No mark: the worker named none, or built the model before workers
  were asked (its one sentence on the score then stands in the opened review item). Concerns never count in the
  priority. The same mark is in the review's rows and at a pilot waiting for release. A model that
  started as a copy also answers the concerns about the model it was copied from: "Concerns about the model it was
  copied from", under the worker's own in the "Product" panel and the opened review item, lists each with
  what the worker said: it holds here too, it is settled, with why, or no answer. Where the
  table has little room (a product open beside it at 1600 px), "Brand", "Key" and "Size" fold into a line under
  the product's name, so "Model", "Review" and "Own score" stay in view. The
  "Product" panel's "Review" part shows the worker's concerns and why, with "Accept this model" while it waits; its "Reference values"
  part shows how the model stands against its family's anchor, its supplier value and its family's literature
  range (one line each), "Preview as anchor" ("Anchor model": how far it is from the family's median and how
  many models would be off it, "Anchor tolerance", "Make it the anchor" — "Accept and make it the anchor" while
  it waits for review), "No longer the anchor", and "Add a supplier value" ("Supplier value entry": "Supplier
  value indicator", "Supplier value", "Supplier value unit", "Supplier value basis", "Supplier value tolerance",
  "Supplier value boundary", "Supplier value source", "Set the supplier value"), "Change the supplier value",
  "Remove".
- The import sheet ("Import product list"): file ("Choose a file…"; the field "Product list file" itself is
  hidden) → mapping table ("Field for <column>" — its last choices, under "Supplier value (scoring only)", take a
  part of the product's supplier value: never a product field, never a key, and "Suggest with AI" sends their
  column without its values; under "No AI sees it", "Sales revenue", "Units sold" and "Private" keep a column from every
  model, never a key, shown only in the product's panel ("Private data"); "Photo
  address" takes the web address of the product's photo: no product data and never a key, so a new address marks no
  model out of date; "Extra field (AI sees it)" is a column no
  field fits, and "Figures AI workers see" below the table names those that hold figures —, "Unit for
  <column>" — a choice for a mass, volume, area or length, typed for "Count of pieces, wash loads"; "Content,
  mixed units" takes no single unit, each value keeps its own; every one of them can take each row's unit from another
  column that feeds no field, "from column: <name>" (for a count under "Unit column for <column>"), and that column
  then shows "Unit of <column>" instead of a field and is no key; proposed where exactly one column holds units and the
  bare numbers belonging to it are clear, otherwise a line under the unit says which column holds units; "Last time ‘<name>’ held
  the units" when the file no longer has the last delivery's; a value whose own unit contradicts the column's is not
  read —, "Category level for <column>"; the reason of each
  proposal next to the column name (a column mapped as a count last time whose values now read as a mass, volume,
  length or area is proposed as a content or as that field, "was a count last time", the longer reason on hover); an area or a length is never proposed
  from the values alone, a width reads the same; for the one
  category column whose cells hold paths "Path order for <column>", "Top level first" or "Top level last",
  proposed from the values, with "Tree: <top> › <below>" for one of them as it will be read and "The values
  read top level last" when it is set against them; for a quantity or "Supplier value" column with a
  value that reads two ways ("1.000 g", "2.500") "Number format for <column>", "1.000,5" or "1,000.5" — proposed
  where the column's own values show their decimal sign ("The column writes ‘0,5 kg’", "‘1.000 g’ reads as
  1000 g"), empty where they cannot tell, write both ways, or write the other way than the last delivery ("…
  choose again"), with both readings of such a value and, as a hint only, what other columns write; while one
  is empty "Show changes" waits and the line beside it names the columns),
  "Identify a product by", "Suggest with AI" → "Columns the model gets" ("Send <column>" for each; columns no AI sees
  cannot be ticked, unmapped figures start unticked, and an unticked extra field becomes Private), "Send <n> columns" (one
  paid request) or "Back" → "Show changes" ("Sales figures": for how many products they are updated, "Photo addresses": for how many products there is one, "Private columns",
  "No longer product data": columns now taken out of earlier deliveries too; new, changed with each
  change — a new text in a cell that could not be read is one, "<field> (not read)" —, back again, missing, cannot
  be imported, warnings; "Families kept" says how many products get a new name or category and keep their
  family; "Contents read as counts, areas or lengths" names each counted, area and length unit as the cells
  write it, with its rows and up to three cells as written, so a misspelt unit shows: "75 m" meant as 75 ml)
  → "Import". When the import did not take some supplier values (no indicator ticked yet, an unreadable value or
  unit), the sheet stays open on them, each with its row and reason, until "Close".
- Profile tab: every field applies when it is left and makes a new revision ("Revision N" and its local time
  at the top). Rows with several controls are named groups ("Allowed sources", "Indicators", "Distribution"):
  `"role=group:Allowed sources >> role=checkbox:web research"`. "Products at a time" (1 to 8, 4 at first) sets
  how many products a batch run builds side by side. Under "Models and budget" a model per role ("Classification
  model", "Pilot models model", "Following models model", "AI review model" — the model that checks every built
  model, "Literature research model"), "Cost cap per pilot in USD" and "Cost cap per follower in USD" side by side,
  the budget; under "Pilots and followers": "Pilots per family" (0 to 3, 1 at first), "Best seller by" ("units sold" at first, or "sales revenue": which of the list's sales figures names the best seller, the first pilot of its family among its typical sizes, or of any size with two thirds of the family's sales), "Release pilots" ("by hand" at first, or "automatically"), "Learn from released models",
  "Followers start" ("as a copy" or "new"); under "Reference values": "Research literature ranges" (off at first;
  a run then researches each pilot family without a fitting range before its pilots start, with web search). There is no setting to skip a person's review: every model waits for acceptance. A change
  under "Goal" or "Data and methods" that leaves
  models ready for review or accepted behind asks first: the dialog "Make models outdated?" names the change
  and how many models; "Change and outdate" writes it, "Cancel" puts the stored value back. The same holds for
  the fixed rules on the Knowledge tab.
- Knowledge tab: the fixed rules — the user's own skills as tick boxes (frozen when ticked; "Take the new
  text" after an edit in Settings), and rules of the portfolio ("Rule R1", "Remove rule R1", "Rule" with the
  plus) — above the "Knowledge base": "Search knowledge", "Knowledge shown" ("All", "Not seen yet (n)": what workers
  wrote and no person has looked at, the entries most models use first,
  with "Mark all as seen" and "Mark K-… as seen"; 200 entries a page), "New knowledge entry" (topic,
  statement, basis, family; "Add entry"), and the table "Knowledge entries" ("Open knowledge entry K-…"; the
  statement cut to three lines, a dataset it cites by code shown by its name). An open entry ("Knowledge entry
  K-…") opens under its own row (one not on the page above the table) and shows its value, scope, basis, the
  models that used it and its history (dates as YYYY-MM-DD hh:mm);
  "Correct the entry" changes its topic, statement, value and basis ("Corrected topic", "Corrected statement", …); it
  and "Withdraw the entry" ask for a reason ("Why it was wrong", "Why it no longer holds")
  and answer with "Models affected" ("Open the model <name>"). "New work order for the models that used K-…"
  opens the Work orders tab with a new draft: the filter `uses_knowledge("K-…")` and the change in words, from
  the entry.
  Entries a worker wrote say in "Holds for" how many families they concern ("Shampoo · 9 of 21 families, 2 open"). The
  worker names none: during a run, a model (the profile's role "Classification") sorts each new or corrected entry,
  and the run's page says "Sorting knowledge entries by the families they concern: 3 questions open". Opened, the
  region "Families it concerns" counts them and gives the model's reason; "Show the families" lists each with where it
  stands and "Leave out <family>" or "Include <family>". What a run did not sort — entries from before, a family that
  came later or whose products changed, a request that failed — the group "Sort knowledge by family" counts, with "Sort
  by family with AI…": the click asks first ("Sort <n> knowledge entries by family with AI?", with the model, the
  provider and about what it costs), "Sort" sends the requests ("Sorting… 3 of 34", "Stop sorting").
  An entry a pilot wrote that its reviewer found breaking a setting of the run carries "Breaks <setting>" in the
  table until it changes; opened, "Reviewer’s objection to K-…" says which words, and that the entry was changed
  since or why the pilot left it. It holds nothing back.
  Contradictions that a check against newer knowledge named stand above the search until they are resolved, and
  the tab counts them ("Knowledge (n)"): region "Contradictions", one group each ("Contradiction between K-0009 and
  K-0005", or "… and profile: system boundary", "… and rule R3") with both sides, the models that could not follow
  both and their reasons, "Open K-… to resolve it", "Open the profile", and "Both hold: K-… and K-…", which asks for a
  note ("How K-… and K-… go together", "Save note"). Both entries carry "Contradicts K-…" in the table. A correction
  or withdrawal of either entry, or a change of that setting or rule, ends it as well; until then the models that
  named it are not selected by `unchecked_knowledge` for that entry.

## How to get there

Switch the mode on (Settings → General → Experimental, once unlocked), then the "Orchestration" row in the
navigation.
The row is there with or without a model; the page needs a workspace, so it comes after the setup sheet.

## Driving it with control-prism

Unlock the Experimental section through the settings bridge and start again, so the window reads it
(preparation, like the seed — not the proof of the switch):

```sh
node scripts/control-prism.mjs read 'window.prism.appSettings.set({ experimentalUnlocked: true })'
node scripts/control-prism.mjs restart
```

Switch the mode on and create a portfolio:

```sh
node scripts/control-prism.mjs click "role=button:Settings"
node scripts/control-prism.mjs click "role=checkbox:Orchestration mode"
node scripts/control-prism.mjs press Escape
node scripts/control-prism.mjs click "css=.navitem >> has-text=Orchestration"
node scripts/control-prism.mjs click "role=button:Create a portfolio"
node scripts/control-prism.mjs type "Portfolio name" Drugstore --enter
node scripts/control-prism.mjs wait visible "role=tab:Products"
```

Importing goes through the platform's file picker, which a proof does not fake. Prepare a list through the
backend instead (preparation, like the seed — not the proof of the import sheet), then reload the page by
leaving it and coming back:

```sh
node scripts/control-prism.mjs read '(async () => { const api = (m, p, b) => window.prism.api(m, p, b).then((r) => { if (r.status >= 400) throw new Error(JSON.stringify(r.body)); return r.body }); const B = "/api/v1/orchestration"; const pf = (await api("GET", B + "/portfolios")).portfolios[0].id; const csv = "Article number;Product name;Brand;Volume;Category\nA-1;Shampoo Repair;Balea;300 ml;Hair care > Shampoo\nA-2;Shampoo Repair;Balea;500 ml;Hair care > Shampoo\nA-3;Liquid soap Sensitive;Isana;500 ml;Body care > Soap\n"; const up = await api("POST", B + "/portfolios/" + pf + "/uploads", { file: "range.csv", data_b64: btoa(csv) }); const s = (await api("POST", B + "/portfolios/" + pf + "/inspect", { upload_id: up.upload_id })).suggestion; return (await api("POST", B + "/portfolios/" + pf + "/import", { upload_id: up.upload_id, label: "Range", mapping: { sheet: s.sheet, columns: s.columns, key: s.key } })).stats })()' --timeout 30000
node scripts/control-prism.mjs click "css=.navitem >> has-text=Overview"
node scripts/control-prism.mjs click "css=.navitem >> has-text=Orchestration"
node scripts/control-prism.mjs wait text "css=.orch-source" "3 products"
```

Give two products a family by hand, open one, and filter:

```sh
node scripts/control-prism.mjs click "role=checkbox:/^Select Shampoo Repair$/ >> nth=0"
node scripts/control-prism.mjs click "role=checkbox:/^Select Shampoo Repair$/ >> nth=1"
node scripts/control-prism.mjs type "Family" Shampoo
node scripts/control-prism.mjs click "role=button:Set family"
node scripts/control-prism.mjs wait text "Product tree" "Shampoo"
node scripts/control-prism.mjs select "Classification state" "Confirmed"
node scripts/control-prism.mjs wait count "css=.orch-table tbody tr" 2
node scripts/control-prism.mjs click "css=.orch-table tbody tr >> nth=0"
node scripts/control-prism.mjs wait text "Product" "column Volume"
```

Sort the models into folders (without a model it says so; on a `--copy` with a built portfolio it asks first, and
the Overview's model list then shows the folders):

```sh
node scripts/control-prism.mjs click "role=button:Sort into folders"
node scripts/control-prism.mjs wait text "css=.orch-products" "There are no models to sort yet"
```

Rename a node and add a rule:

```sh
node scripts/control-prism.mjs click "css=.orch-tree-row >> has-text=Hair care"
node scripts/control-prism.mjs click "Rename node"
node scripts/control-prism.mjs type "Node name" "Hair" --enter
node scripts/control-prism.mjs wait text "Product tree" "Hair"
node scripts/control-prism.mjs click "role=tab:Knowledge"
node scripts/control-prism.mjs click "role=button:Rule"
node scripts/control-prism.mjs type "role=textbox:/^Rule 1$/" "Electricity: German consumption mix" --commit
node scripts/control-prism.mjs wait visible "role=textbox:/^Rule R1$/"
```

Choose a pilot before a run (needs a family of two or more ticked products; nothing is sent until the dialog's own
"Build models"):

```sh
node scripts/control-prism.mjs click "role=button:Build models"
node scripts/control-prism.mjs click "role=button:Choose the pilots yourself"
node scripts/control-prism.mjs click "role=button:/^Swap /"
node scripts/control-prism.mjs type "role=combobox:/^Product instead of /" "Kids"
node scripts/control-prism.mjs press ArrowDown Enter
node scripts/control-prism.mjs wait text "role=dialog" "Chosen by you"
node scripts/control-prism.mjs click "role=dialog >> role=button:Cancel"
```

Open the review and the results (empty until a run has published models):

```sh
node scripts/control-prism.mjs click "role=tab:/^Review queue/"
node scripts/control-prism.mjs wait visible "role=group:Review thresholds"
node scripts/control-prism.mjs click "role=tab:Results"
node scripts/control-prism.mjs wait visible "role=table:Spread per family"
```

Open the assortment (one empty card until a model has a result; without units sold it counts one of each):

```sh
node scripts/control-prism.mjs click "role=tab:Assortment"
node scripts/control-prism.mjs wait visible "role=region:Assortment"
```

Save a version and open it (needs a finished model; "Save version …" is off without one):

```sh
node scripts/control-prism.mjs click "role=tab:Versions"
node scripts/control-prism.mjs click "role=button:/^Save version/"
node scripts/control-prism.mjs wait visible "role=dialog:Save version"
```

Open a model of a saved version as a copy (with one saved version and one product; else name them in full):

```sh
node scripts/control-prism.mjs click "role=button:/^Open version/"
node scripts/control-prism.mjs click "role=button:/as it was$/"
node scripts/control-prism.mjs click "role=button:Open as a copy"
node scripts/control-prism.mjs click "role=button:Open copy"
```

A work order (needs products with a model, so a batch run before it; the dry run itself costs nothing):

```sh
node scripts/control-prism.mjs click "role=tab:Work orders"
node scripts/control-prism.mjs click "role=button:New work order"
node scripts/control-prism.mjs type "Filter" 'family = "Shampoo"'
node scripts/control-prism.mjs wait text "What the filter selects" "2 match"
node scripts/control-prism.mjs click "role=button:Edit the plan as JSON"
node scripts/control-prism.mjs type "Plan as JSON" '{"steps": [{"kind": "set_study_field", "field": "reference_year", "value": "2026"}]}'
node scripts/control-prism.mjs click "role=button:Check and use"
node scripts/control-prism.mjs wait text "role=region:What should change" "reference year"
node scripts/control-prism.mjs click "role=button:Dry run"
node scripts/control-prism.mjs wait visible "role=table:Targets"
```

Switch it off, see the models untouched, and remove the data:

```sh
node scripts/control-prism.mjs click "role=button:Settings"
node scripts/control-prism.mjs click "role=checkbox:Orchestration mode"
node scripts/control-prism.mjs press Escape
node scripts/control-prism.mjs wait text "css=.orch-view" "switched off"
node scripts/control-prism.mjs wait count "css=.navitem >> has-text=Orchestration" 0
node scripts/control-prism.mjs click "role=button:Settings"
node scripts/control-prism.mjs click "role=button:Remove…"
node scripts/control-prism.mjs click "role=button:Remove orchestration data"
node scripts/control-prism.mjs wait text "css=.modal-backdrop" "was removed"
```

- Rows are named by the product ("Select Shampoo Repair"), rules by their number ("Rule R1"; "Rule 1" until
  the rule is stored): names assembled from data, matched as patterns. Two products of one name need `nth=`.
- The family field offers the portfolio's families as you type (a datalist).
- The classification bar's button names the count, the model and the estimate, so it is matched by its
  start: `"role=button:/^Propose families/"`. Clicking it costs money.
- A batch run is started by ticking products, `"role=button:Build models"` and the dialog's
  `"role=dialog >> role=button:Build models"`; it costs money, like the classification run. It needs a
  background database and methods in the profile, otherwise the page says which is missing. Once it
  works, `"role=region:Batch run"` shows it, `"role=button:Open run board"` opens `"role=region:Run board"`,
  and `"role=button:Pause batch run"` or `"role=button:Stop batch run now"` halts it.
- Product names in the board's buttons come from data: `"role=button:/^Take over /"`,
  `"role=button:/^Open the chat of /"`, `"role=button:/^Open the pilot /"`; families in the release too:
  `"role=rowgroup:/^Family / >> role=button:/^Leave out /"`. A closed family shows its row only: open it
  with `"role=button:/^Pilots of /"` before driving its pilots or its playbook.
- The review's buttons carry counts and product names: `"role=button:/^Accept all green/"`,
  `"role=button:/^Accept selected/"`, `"role=button:/^Why .* has its priority$/"`,
  `"role=button:Send outdated models back to review"`, `"role=button:/^Send .* back to review$/"`; decisions by their id,
  `"role=group:/^Decision D-/ >> role=button:/^Answer D-/"`, `"role=group:/^Family report D-/ >> role=button:/^Keep D-/"`.
- Delivered values in doubt are named by field and product: `"role=button:/^Wrong: the volume of /"`; one doubt is
  `"role=group:/^Delivered value V-/"`. In a decision a judgement waits for "Answer D-…", in the list it counts at once.
- Work orders are named by their title, targets by their product: `"role=button:/^Open the work order /"`,
  `"role=button:/^Restore the model of /"`, `"role=combobox:/^Candidate for /"`. "Start" runs the order's
  targets as a batch run; one that goes to the AI worker costs money, a plan's steps do not. With such a target
  it asks first: `"role=dialog >> role=button:Start"` starts it. The proposal buttons carry the model and the
  estimate: `"role=button:/^Propose a filter/"`, `"role=button:/^Propose a plan/"`.
- Knowledge entries are named by their id, matched as a pattern: `"role=button:/^Open knowledge entry /"`;
  the correction's fields by their purpose (`"Corrected statement"`, `"Why it was wrong"`, then
  `"role=button:Save correction"`); the answer is `"role=status:Models affected"`.

## Gotchas

- Product photos need the web, so a sealed instance fetches none. A server is asked only at an https address on the
  standard port, and only when its name leads to the public internet: a photo served from this computer fails with
  "leads into a private network", which is the thing to prove, not a fault.
- The import sheet's first step is the platform's file picker: manual. Its later steps are covered by
  `views/orchestration/ImportSheet.dom.test.tsx`; driven by hand, choose a file and the rest is clickable.
- A list imported through the backend (above) is not seen by an open page until it reloads: leave the page
  and come back.
- The source line counts the rows of the latest delivery ("3 products · 1 missing from the latest delivery"),
  not every product the portfolio has kept.
- The profile's dropdowns are labelled by their row, not by an aria-label: `"role=combobox:System boundary"`.
- "Propose families" and "Suggest with AI" send requests to the provider; without a key they end in the
  provider's error. Not for a proof unless the person running it asked.
- The estimate on the button asks OpenRouter for the model's price when an OpenRouter key is present;
  without one it names the model only. The same holds for "Propose a filter" and "Propose a plan" while a draft
  work order is open.
- The page keeps the open portfolio while the app runs; after a restart it opens the first.
- While a batch run works it holds the workspace: edits from the window, MCP clients or another chat get
  "reserved" refusals, and switching the workspace is refused, until the run is stopped or ends — except
  in a model taken over, which is yours at once. After a restart a run that was working is "Paused" and
  waits for "Resume batch run"; nothing resumes by itself.
- A run pauses by itself when its budget cannot hold another product, when what it spent reaches the
  budget (then every product in hand stops at once), when its provider was overloaded three times within
  five minutes or failed a turn, when more than three of a family's first ten products need attention, or
  when the same check failed five times in a row with the same message. The board says which.
- Pause lets the attempts in flight finish; the run shows "Pausing" until they have, which can take minutes.
- A product whose model is ready for review or accepted is left out of a new run, and so is one that a
  run not ended yet (working or paused) still holds; the page says how many were left out. A product
  whose model an earlier run left "Being built" keeps that model: the new run continues it, no "(2)".
- A pilot sent back for revision has its three attempts and its cap anew; its model reads "Outdated" with your text until
  it is handed in again. "Cancel remaining" before its worker began gives the model back as it was.
- An attempt ended by "Stop batch run now", a product's own Stop or Take over, or by the provider's
  failure does not count against the three a product gets.
- A run builds its pilots first only for families not released before (by an earlier run, or with an
  accepted model; a run released by hand does not count a family another run released itself); with "Pilots per family" 0 every product starts at once. A product without a family is
  built like a pilot and needs no release.
- A follower built as a copy keeps the assumptions it came with, marked as inherited; the run does not finish
  it while one stands unchanged in the model. The model of a copy is named like any other model.
- Correcting or withdrawing a knowledge entry marks the models ready for review or accepted that used an
  older version "Outdated"; models still being built see the new version when they publish.
- A delivery that changes a product's data marks its model ready for review or accepted "Outdated" at once,
  with the changed fields. A model a work order is changing meanwhile, or one deleted meanwhile, turns
  "Outdated" when the order leaves it as it was or its deletion is undone ("Changed meanwhile: product data.").
- A confirmed change of the profile under "Goal" or "Data and methods", or of the fixed rules, marks the models
  ready for review or accepted that were built on the earlier one "Outdated" at once ("The profile changed:
  indicators."; "The fixed rules changed: R12 added."), and a new run rebuilds them. "Models and budget" and
  "Pilots and followers" (the budget, products at a time, the models per role, the cost caps) never make a
  model outdated, also not when it is accepted, maintained by a work order or restored.
- Changing a model ready for review or accepted outside a run — in the canvas, the chat or through an MCP
  client, an undo or redo included — marks it "Outdated" at once with the step ("Changed outside a run: …").
  A step that leaves the model as it was (an amount saved as it stood) changes nothing; moving a process into
  "My processes" marks the models that drew on it too. Undoing the change does not make the model current
  again. A change in what it draws on (a process in "My
  processes", a project parameter) shows when it is accepted or restored.
- An outdated model whose indicators alone changed, or that was changed outside a run, goes back to review
  without AI: "Back to review…" on the "Outdated" group asks first ("Send n models back to review?", with why
  the others stay; "Send n back"), "Back to review" on a row sends that one. A run without AI ("Back to review:
  n models of …" on the Runs tab) calculates them again as they are and checks them; they wait in "Back without
  a run", each saying what changed since a run built it ("Back without a run: indicators added: …"), and
  "Accept all green" leaves them out. Changed product data, another part of the profile, the fixed rules or
  knowledge need a new run: such a model stays "Outdated" and its reason says why ("Not back in review without
  a run: …").
- Before that change, the Model page says it: while the open model is ready for review or accepted, a bar above
  the canvas ("Orchestration state of this model") reads "This model is accepted in portfolio “…”: a change here
  marks it outdated, and “Back to review” in the review queue checks it again." ("waits for review" before
  acceptance). It asks nothing and blocks nothing. After the change it reads "This model is outdated in portfolio
  “…”: “Back to review” in the review queue checks it again, unless only a new run answers what changed." with the
  step, and so it does for any outdated model. Nothing shows with the mode off, for a model no run built
  or one a run is building.
- The assistant hears the same before it changes the model: the chat before every turn while its model is ready
  for review or accepted; an external agent in `orientation`, in `get_current_model` and when `canvas_view`
  opens another model (an outdated one too, with what made it so). An external agent that writes to such a model
  without having heard it (no `orientation`, another model named by `database` in any spelling, or an input of it
  tagged by its uid alone) gets its first change back unrun, with the same words; the same call sent again runs.
  A new model, a method or the report changes no model and is never held. It makes a change the user asks for and then says
  the model is now outdated, and asks first before a change nobody asked for. With the mode off nothing is read.
- Accepting, answering a decision, the thresholds, a supplier value, an anchor and the anchor tolerance change
  orchestration data, so they are refused while a batch run works; pause it first. A literature research
  outside a run is refused while one works: its first phase researches its own families. An answered decision lets its products go on
  when the run is resumed ("Decisions answered" on the board); nothing resumes by itself.
- A model is accepted only if it still is what was published: one changed since is marked "Outdated" with
  what changed, and the next run rebuilds it.
- No reference value is in a worker's briefing. A supplier value and an anchor only score; the literature range
  also goes to a second, short pass of the AI review when a model's result lies more than a factor of two outside
  it, and to the worker only with the finding that pass names ("Reference range: …": what the reviewer quoted from
  the model as the likely cause and which way the result lies, never a figure of the range or how far), with the
  counted studies to read up on. A worker's knowledge entry or assumption that cites one of them is refused.
- A research starts no further request once it has spent its cap (the one under way can pass it, and its answer
  counts), and a batch run does not start while a research of the Results tab
  still works.
- A study whose boundary is wider than the profile's (to the shop) counts as an upper bound, a narrower one (at the
  farm gate) as a lower bound. A range made only of one kind stays open on the other side (at most, at least) and
  reads "boundary approximated"; a result counts against it only beyond its end. A range from one study counts
  with fewer points, and only a range from two or more, closed on both sides, takes points off a model inside it.
  From three counted studies on, one lying more than ten times from the median of the others is "Not counted: an
  outlier" with both figures; they go one at a time, the farthest first, while three or more remain.
- A reference value never makes a model outdated: switching the research on, a new range, a supplier value or an
  anchor changes the review priority when it is next read, for models already accepted too (they stay accepted).
- Results of a model waiting for review are those it was published with; once accepted, those accepted.
- The Assortment tab never extrapolates. A product counts only with units sold from its list's last delivery that had
  the column and a result that can be put per piece for certain: units sold in "Tsd", a model of one wash load where the
  data do not say how many a pack holds, a pack that changed its size, or a result for another system boundary than
  the profile's leave it out, with the reason. No AI model sees the tab's figures, the sums included.
- A version never changes and is part of nothing that is freed; only deleting it, its portfolio or all orchestration
  data removes it. Sales figures and private columns are not in it; a column made private later leaves the product data in
  every version too, and the version says which. A batch run that works refuses saving. Its model is not one of the
  workspace: it is shown as tables, not on the canvas.
- A comparison states a difference only where both results are of the model as it stood and have the same reference,
  unit, method factors, functional unit, system boundary and life-cycle stages; else the cell says what is missing.
  Another background is named and does not prevent a difference.
- What a model has seen of the knowledge base is recorded when it is published: the entries its worker was shown,
  each at its version, under the product data and the family of that moment. A work order is the exception: its worker
  may have been told to change nothing else, so only an entry it applied closes. An entry stays open for the model
  until then, or until a re-check's worker has answered it applied, already followed or not applicable; a
  correction, new product data or another family open it again, a restored model has seen again what it had seen
  before. A re-check hands each target the entries open at its start (one written later waits for the next check),
  its workers write, correct and claim nothing in the knowledge base, and an accepted model the worker leaves as it
  was stays accepted.
- Only a clear "no" keeps a knowledge entry from a family: its workers are then not shown it, and its finished models
  not checked against it. An entry that is not sorted yet, or that the model is unsure about, counts as concerning the
  family. A correction is sorted anew, and a family's "no" goes when it gets another product or other product data; a
  person's choice stands above the model's until the entry is corrected. Entries a person wrote are never sorted.
- A work order's draft is saved a moment after the last keystroke; there is no save button. A dry run made
  before the filter or the plan changed is "out of date", and Start stays off until it is run again; a model
  edited since the dry run makes Start refuse with its name.
- A product whose data does not say whether the filter holds is left out of the order and counted as
  "cannot be decided"; it is never selected for want of evidence. The same holds for a plan's steps inside a
  model: an input whose name or CPC code is unknown is left alone, and the dry run says so.
- A step that finds the model holding neither the value the dry run read nor the new one stops its target
  ("Failed", with the step); the model keeps the steps before it until "Restore". Restore is refused for a
  model renamed since, while a batch run holds the workspace, and for a target its run has not let go yet
  (paused or cut off by a restart: "Cancel the rest of the batch run" first).
