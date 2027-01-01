# PrismLCA privacy notice

*Version of 31 December 2026. This notice ships with the app and describes the build it comes with. The website www.prismlca.com has its own notice.*

## Who is responsible

Jonas Harth, contact@prismlca.com. PrismLCA is a private open-source project; there is no company behind it and no data protection officer, because the law requires none for it.

## The short version

PrismLCA runs on your computer. There is no account, no cloud, no telemetry, no crash reporting, no analytics and no licence server. Your models, databases, results, reports and chats are files on your machine. The online features below send the parts they name directly to the service you use; the developer of PrismLCA receives none of it.

Nothing leaves your computer unless you switch a feature on, enter an API key, or click a button that says it will contact a server. Every such feature is listed below with what it sends and to whom. Without a key and without a click, PrismLCA makes no request at all.

## Connections you can switch on

### Update check

*Trigger:* the button **Check for updates** under Settings → About. PrismLCA never checks on its own.
*Sent to:* GitHub, Inc. (a Microsoft company, USA), which hosts PrismLCA's releases. GitHub takes part in the EU–US Data Privacy Framework; how long GitHub keeps request logs is described in [GitHub's privacy statement](https://docs.github.com/site-policy/privacy-policies/github-general-privacy-statement).
*Data:* your IP address and the PrismLCA version you run. No device or installation identifier.
*Legal basis:* Art. 6(1)(b) and (f) GDPR — you ask for the check; the download starts only after you confirm it.

### News on the start page

*Trigger:* the button **Load news from prismlca.com** on the start page, or the switch *Load news at every start* under Settings → General, which is off until you turn it on.
*Sent to:* prismlca.com, hosted by Hetzner Online GmbH (Germany) on servers in Helsinki, Finland, and delivered through Cloudflare, Inc. (USA; Data Privacy Framework participant).
*Data:* your IP address and the time of the request. Server logs are kept for no longer than seven days.
*Legal basis:* Art. 6(1)(a) GDPR — your consent, given by the click or the switch, withdrawn by turning the switch off.

### Search model download

*Trigger:* the dialog on first start. PrismLCA searches databases with a language model that runs locally; it is not part of the installer, so the first start asks whether to download it (about 2.3 GB). Without it PrismLCA does not run; the dialog offers to quit instead.
*Sent to:* Hugging Face, Inc. (USA), huggingface.co.
*Data:* your IP address and the download library's user agent, which names the versions of that library, of Python and of PyTorch. The library's usage telemetry and its automatic weight conversion, which would otherwise contact the site again, are switched off. Nothing about you or your workspaces. The download happens once; afterwards the model is loaded from your disk only.
*Who processes it:* the request goes from your computer straight to Hugging Face, which handles it as the operator of its site under its own [privacy policy](https://huggingface.co/privacy); the developer of PrismLCA receives nothing. We point PrismLCA at that download because the search then works offline: only an IP address and a library version leave your computer, once, for a model that keeps every later search local.

### AI assistant, report writer and import matching

*Trigger:* an API key you enter under Settings → AI → Provider, and then every message you send, every chapter you let the assistant write, every import you let it match, and, in the experimental orchestration mode (off until you switch it on under Settings → General), every classification run, every batch run ("Build models", and a work order's Start for the targets it hands to the AI worker), every mapping proposal, every filter or plan proposal for a work order and every pre-check of a work order you start.
*Sent to:* the provider you chose — OpenRouter, Inc. (USA), Anthropic (USA, its Claude API), Google (its Gemini API), Mistral AI (France, its API) or OpenAI (USA). Your key means your contract: the provider processes what PrismLCA sends under its own terms and privacy policy ([OpenRouter](https://openrouter.ai/privacy), [Anthropic](https://www.anthropic.com/legal/privacy) with its [commercial terms](https://www.anthropic.com/legal/commercial-terms), [Google](https://policies.google.com/privacy) with its [Gemini API terms](https://aistudio.google.com/docs/terms), [Mistral](https://legal.mistral.ai/terms/privacy-policy) with its [terms](https://legal.mistral.ai/terms), [OpenAI](https://openai.com/policies/privacy-policy)). PrismLCA has no server in between and never sees your key or your conversations.
*Data:* your message, the conversation so far, the parts of your model and results the assistant is working on, including the study metadata such as the author and organisation on the report cover, the results of the tools it calls (which can include names and values from your background databases), attachments you add, and the skills and report text involved. A classification run sends, for each product of a list still waiting for a family, its name, brand, category, size and the beginning of its description, ingredients, materials and packaging, with the families the list has so far; a mapping proposal sends the names of the columns you leave ticked and up to five values of each (of a column with supplier values the name alone). A batch run sends, for each product it builds a model for, all the data delivered for that product with the column each value came from, except supplier values and the columns you map as sales revenue, units sold or private, which are sent to no model; while *Product photos from the web* is on, the product's saved photo and, for a model that starts as a copy of another product's, that product's saved photo too; it also sends the portfolio's processing profile and fixed rules (with the full text of the skills chosen for them) and the knowledge the portfolio's batch runs recorded that applies to it; for a product that follows its family's pilots, also how the closest released or accepted model of its family is built (its processes, amounts and datasets), its assumptions and the knowledge entries it used, unless "Learn from released models" is off in the profile. From then on it works on that product's model the way the chat does, with nobody at the window. A filter proposal for a work order sends your description of the products, the names and descriptions of the fields a filter can use, and the names of the portfolio's families; a plan proposal sends your description of the change and the name of the background database. A work order target handed to the AI worker sends what a batch run sends for its product, and also the work order: its description and plan, what its dry run found in that model (processes, datasets and their values), and, when the product data changed, each changed field with its value before and after. Web search runs on the provider's side; PrismLCA does not choose or know the search engine behind it. With it, the provider can also open a web page for the assistant, such as one whose address you pasted; the website sees a request from the provider's servers, not from your computer. The chat searches the web only while web search is on (Settings → AI → Chat, and the chat's + menu). A report's literature search is separate from that setting: writing the Introduction, or a written chapter such as the Interpretation, always searches the web while that chapter's "Search the literature" box is ticked (as it is unless you untick it), even when web search is off for the chat. A PDF attached for a model that cannot read PDFs itself is converted to text by OpenRouter's parser, which runs at Cloudflare, Inc. With OpenRouter, the requests of a chat, and those of each report chapter's writer and second reader, also carry a random routing key, so that one conversation reaches the same provider and finds its cached prompt again. The key exists only in PrismLCA's memory and is replaced after an hour without a request and whenever PrismLCA restarts; it says nothing about you or your computer. Without it, OpenRouter groups the same requests by their opening messages.
*What PrismLCA does on your behalf:* it asks OpenRouter for providers that do not collect data (`data_collection: deny`) and for endpoints that retain nothing (`zdr`), and, unless you switch it off under Settings → AI → Provider, only for the providers on PrismLCA's allowlist (`only`); your OpenRouter account's own provider settings apply on top. Anthropic, OpenAI and Google models are exempt from the second request by default, because some of them have no such endpoint; they then run under the vendor's own retention terms. That includes the default chat model on OpenRouter, OpenAI's GPT-6.2 Sol, and every Gemini model: Google serves them only from its own endpoints (Vertex AI and Google AI Studio), which keep prompts for a limited time to detect abuse. Settings → AI → Limits lets you make any of the three vendors strict. With OpenAI as your provider, PrismLCA sends requests without server-side storage (`store: false`). With Google as your provider, it does the same (`store: false`; Google's interface otherwise keeps each exchange so that a later request can continue it). For a key from a Google Cloud project with billing, Google's terms say that it does not use prompts and responses to improve its products and logs them for a limited time only to detect abuse; prompts answered with Google Search are kept for 30 days. Google gives the pages its search cited as links through its own servers; PrismLCA follows each of them once, at Google, to learn the page's address, without sending anything from your conversation. With Anthropic as your provider, there is no storage or retention setting a request could carry, so PrismLCA sets none; Anthropic's terms say that it does not use API inputs and outputs for training without your permission and deletes them within 30 days, that requests to Claude Fable 5.2 and Claude Opus 5.6 are kept for 30 days for safety review, and that inputs and outputs its systems flag as a usage-policy violation are kept for up to two years. PrismLCA uses Anthropic's web search and page fetch in their basic forms, which run no code on Anthropic's side; the page fetch opens only addresses that already appear in the conversation. With Mistral as your provider, there is likewise no retention or training setting a request could carry, so PrismLCA sets none. Mistral runs every model PrismLCA offers there on its own servers, the GLM and DeepSeek models included. Mistral's terms say that it keeps inputs and outputs for 30 days to detect abuse, and that it may use them to improve its models unless your organisation opts out in Mistral's admin settings; data sent to a model Mistral offers as a preview — among PrismLCA's, DeepSeek V4.1 Flash — may be used even then. Zero retention is granted by Mistral on request, per organisation, and covers neither preview models nor web search. PrismLCA sends the requests to Mistral's EU endpoint, which Mistral serves from data centres in the EU and EFTA countries; Mistral says that account and billing data may still be handled outside the region. Only the web searches of PrismLCA's research helpers go to Mistral's global endpoint, for which Mistral commits to no location, because the EU endpoint offers no web search; they reach it through Mistral's conversations interface, with storage switched off (`store: false`). These are requests to the provider, not guarantees from PrismLCA.
*Lists from OpenRouter:* with an OpenRouter key, PrismLCA also asks OpenRouter for public lists: the prices of PrismLCA's OpenRouter models when Settings → AI → Models opens, and those of the writing and the reading model when you open Revise… on a report chapter, for its cost estimate; the price of the classification model while the orchestration page shows products waiting for a family, for the estimate on its button, and that of the chat model while a draft work order is open there, for the estimates on its Propose a filter and Propose a plan buttons, and that of the review model when you click Pre-check with AI… there; the full model list when you open Add model; and the names of OpenRouter's providers when you open the allowlist editor under Settings → AI → Provider. These requests carry your key and your IP address and nothing from your work; PrismLCA keeps the answers for an hour. Without an OpenRouter key none of them is made.
*Who is responsible:* the developer of PrismLCA receives neither your prompts, nor your files, nor your key; your provider's terms govern what it does with them. If you send personal data about other people, you are responsible for having a legal basis for it and for any contract or transfer safeguards it needs.

### Voice input

*Trigger:* the microphone button in the chat, while a provider key is present. Recording starts on click and stops on click.
*Sent to:* the same provider as the assistant (OpenRouter's Whisper endpoint, Google's Gemini 3.5 Transcribe or OpenAI's transcription model), under your contract with it. Anthropic has no speech model, and Mistral offers its current one only as a preview, which it may use to improve its models; so under Anthropic and Mistral the chat shows no microphone and nothing is recorded.
*Data:* the audio you recorded and the language you picked. The transcript is then sent as your chat message.

### Transport distances

*Trigger:* a key or token you enter under Settings → Transport distances, then the Distances panel, its address suggestions while you type, and the assistant's distances tool.
*Sent to:* HeiGIT gGmbH (Heidelberg, Germany) for openrouteservice, or Mapbox, Inc. (USA) if you choose it as geocoder, under your account with them.
*Data:* the place names and addresses you type, a country code if you set one, and coordinates for routing. An address can be personal data — a supplier's site, someone's home — so type only what you need.

### Waste statistics (Eurostat)

*Trigger:* the assistant's Eurostat tool, on while a provider key is present and until you switch it off under Settings → AI → Chat or in the chat's "+" menu.
*Sent to:* the European Commission's Eurostat API (EU).
*Data:* the dataset code and the filters — country, waste and material codes, years. Nothing from your workspace.

### Product photos

*Trigger:* the button **Fetch … photos…** on the Products tab of the experimental orchestration mode, and only while the switch *Product photos from the web* under Settings → General → Experimental is on; it is off until you turn it on. Before anything is asked for, a dialog names every server with its number of photos, and only the ones you leave ticked are contacted. Importing a list and opening a product contact none of them.
*Sent to:* the servers your own product list names in its photo addresses, usually those of a shop or a manufacturer, and nobody else: a server that passes the request on to one you did not tick is not followed. Such a server can be anywhere in the world.
*Data:* your IP address, the address of the photo as your list gives it, and the PrismLCA version. No cookie, no referrer, no identifier. The server sees which photos are asked for. The photos are kept in the workspace until you delete the portfolio; a batch run then sends a product's photo to your AI provider with the product's other data, as described above.
*Legal basis:* Art. 6(1)(b) GDPR — you ask for the photos; the server's operator handles the request under its own privacy policy, and the developer of PrismLCA receives nothing.

### External agents (MCP)

*Trigger:* the switch **Let external agents drive PrismLCA (MCP server)** under Settings → AI → MCP, off until you turn it on. While it is on, an AI client on this computer that you connected yourself — Claude Code, Codex, Claude Desktop — can read and change your models through the same tools as the assistant, and read the reports of a model. While the second switch there, **External agents may write report text**, is on (it is until you turn it off), a client can also write and edit the text of report chapters, add, rename, move and delete chapters, and fill the abbreviation list. Every change is logged under the client's name. A change to a model can be undone; before an operation that cannot be undone — deleting a report chapter is one, because reports keep no undo — the client has to ask you in PrismLCA. Report text is taken back differently: a chapter a client wrote or edited is marked with the client's name, the report exports as a draft until you approve it, and the wording from before stays in the chapter editor under "Earlier wording", from where you put it back.
*Sent to:* nowhere by PrismLCA. The client runs on your computer and reaches PrismLCA over a local connection (127.0.0.1) that never leaves it. What the client does with the answers — typically, send them to its own AI provider — is governed by that client and by your contract with its provider, not by PrismLCA.
*Data:* whatever the client asks for: model contents, search results from the background databases, calculation results, study metadata, and report chapters — their text, the values they print, the rows of their tables and figures, your instructions to the writer and the open points noted under them.
*Legal basis:* Art. 6(1)(b) GDPR — you switch the connection on; the client's provider is your own contract with them.

### Links

Links in PrismLCA open in your browser. From there on, the page you opened applies its own rules.

## What stays on this computer

PrismLCA keeps, in your user folder and inside each workspace: your settings, your API keys (encrypted with the operating system's key store where one exists), the models and databases you imported, the search index, the complete transcripts of your chats with the assistant including what its tools returned, copies of the files you attached, the assistant's research and review notes, your reports, and an audit log of changes. Deleting a workspace removes its files; deleting the PrismLCA user folder removes the rest. PrismLCA uploads none of it on its own; only the online features above send the parts they name, and only when you use them.

## What we never do

We do not sell, share or rent personal data. We do not profile anyone and make no automated decisions about anyone. We do not collect usage data. Apart from the one-time download of the search model, which PrismLCA needs to run, no feature above is required: leaving it off only means that feature is unavailable.

## Your rights

Where PrismLCA's developer processes your data — the update check via GitHub and the news feed, both of which see an IP address — you have the rights of access, rectification, erasure, restriction of processing and data portability (Art. 15–20 GDPR), and the **right to object** to processing based on legitimate interests (Art. 21 GDPR). Consent you gave can be withdrawn at any time with effect for the future, by turning the feature off. You can lodge a complaint with a supervisory authority; the one responsible for PrismLCA's developer is the Landesbeauftragte für den Datenschutz und die Informationsfreiheit Baden-Württemberg, Germany (www.baden-wuerttemberg.datenschutz.de).

Write to contact@prismlca.com. We keep no records about app users beyond the server logs named above; if we cannot find data relating to you in them, we will tell you, and you can give us details that help us find it.

## Users outside the EU

The same rules apply to everyone, wherever you are. PrismLCA sells or shares no personal information in the sense of the California Consumer Privacy Act or any similar law, and collects none it could sell.

## Changes

A changed notice carries a new date at the top and appears in the app's What's-new list. The copy in the app is the one that applies to that version.
