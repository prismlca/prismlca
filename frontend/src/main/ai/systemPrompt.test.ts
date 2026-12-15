import { describe, expect, it } from 'vitest'
import { CALL_ORDER_RULE, CHART_RULE, buildSystemPrompt } from './systemPrompt'
import { PARALLEL_SAFE_TOOLS } from './tools/registry'

const base = { activeDb: 'window-study', skills: [] }

describe('buildSystemPrompt', () => {
  it('names the background database instead of saying "ecoinvent"', () => {
    // A model that only ever hears the generic word writes the version and the system model from
    // memory. Measured: the study metadata came out as "Cut-off (ecoinvent APOS)" — two
    // different system models in one field — on a database plainly called `ecoinvent-3.12-cutoff`.
    const p = buildSystemPrompt({ ...base, backgroundDbs: ['ecoinvent-3.12-cutoff', 'biosphere3'] })
    expect(p).toContain('ecoinvent-3.12-cutoff')
    expect(p).toContain('biosphere3')
    // And it has to say what to DO with the name, or it is just another fact in a long prompt.
    expect(p).toMatch(/system model/i)
    expect(p).toMatch(/not interchangeable/i)
  })

  it("introduces the released library as the user's own, with its duties and its limits", () => {
    const p = buildSystemPrompt({ ...base, libraryDbs: ['My processes'] })
    expect(p).toContain('My processes')
    // The three things the model must know: whose data it is, that hits are marked, and that it is
    // NOT vetted background data.
    expect(p).toMatch(/maintains THEMSELF/i)
    expect(p).toMatch(/"library": true/)
    expect(p).toMatch(/not treat it as a[\s\S]*vetted background/i)
  })

  it('says nothing about the library when the chat withheld it', () => {
    const p = buildSystemPrompt({ ...base, libraryDbs: [] })
    expect(p).not.toMatch(/own library/)
  })

  it('says nothing about background databases when none are known', () => {
    const p = buildSystemPrompt(base)
    expect(p).not.toMatch(/background database\(s\) available/)
  })

  it('reads the same for every model, so one chat can read the prefix another chat cached', () => {
    // The model's name arrives in the note that opens each user turn (turnNote.ts). Named here, it made
    // the block a different one per model: fifty models built in a row paid the tools and the prompt in
    // full fifty times.
    const chat = buildSystemPrompt({ ...base, modelScope: true })
    expect(buildSystemPrompt({ ...base, modelScope: true, activeDb: 'Another model' })).toBe(chat)
    expect(buildSystemPrompt({ ...base, modelScope: true, activeDb: null })).toBe(chat)
    expect(chat).not.toContain('window-study')
    expect(chat).toContain('`[Active model: …]`')
    expect(chat).toContain('the latest note is the one that holds')
  })

  it('without the per-turn note (MCP), names the active model itself', () => {
    expect(buildSystemPrompt({ ...base, perTurnNote: false })).toContain('currently: `window-study`.')
    expect(buildSystemPrompt({ ...base, perTurnNote: false, activeDb: null })).toContain('none is open')
    expect(buildSystemPrompt({ ...base, perTurnNote: false })).not.toContain('[Active model:')
  })

  it('makes the study language the one source for answers, questions and artifacts (V291)', () => {
    // The old rule governed only the ANSWERS, so one run produced English answers over German
    // process names and German ask_user questions. Deliberately also for the answers: a wrong
    // setting then shows itself in the first reply instead of hiding in the artifacts.
    // Since V418 the language itself travels in the per-turn note (turnNote.ts), so the rule reads the
    // same with and without a recorded language — that sameness is what keeps the prefix cached.
    const p = buildSystemPrompt({ ...base, studyLanguage: 'de' })
    expect(p).toContain('[Study language: German]')
    expect(p).toMatch(/answers.*ask_user.*process names/s)
    expect(p).not.toMatch(/Answer in the user's language/)
    expect(p).toBe(buildSystemPrompt(base))
  })

  it('says the note comes from the app and is no part of a reply — after the rule, not in its place', () => {
    // GPT-6 Luna opened nearly every answer with a copy of the note; turnNote.ts drops what slips through.
    // Said up front, with "the user neither writes nor sees it", the sentence cost the note its authority:
    // Luna answered a German question in German under an English study language.
    const p = buildSystemPrompt(base)
    expect(p).toMatch(
      /so it stays one language from then on\. The bracketed lines .* added by the app — never copy them into your reply\./
    )
    expect(p).not.toMatch(/neither writes nor sees/)
  })

  it('tells the model what to do while no language is recorded, and asks for it to be recorded', () => {
    const p = buildSystemPrompt(base)
    expect(p).toContain('[No study language recorded yet]')
    expect(p).toMatch(/record it \(model_info/)
  })

  it('without the per-turn note (MCP), names the recorded language and keeps the rest of the rule', () => {
    const chat = buildSystemPrompt({ ...base, studyLanguage: 'de' })
    expect(buildSystemPrompt({ ...base, studyLanguage: 'de', perTurnNote: true })).toBe(chat)
    const p = buildSystemPrompt({ ...base, studyLanguage: 'de', perTurnNote: false })
    expect(p).toContain('The study language of this model is **German**')
    expect(p).not.toMatch(/bracketed|\[Study language:|\[No study language/)
    // Only the two rules the note carries differ between the texts: the language, and which model is active.
    const sameModelLine = (text: string): string =>
      text.replace(
        /(That model is the \*\*active model\*\*)(: the bracketed note[^.]*\.| — currently: [^.]*\.)/,
        '$1.'
      )
    const [chatBefore, chatAfter] = sameModelLine(chat).split(/\n- Every user turn opens with[^\n]*/)
    expect(chatBefore).not.toContain('bracketed note that opens')
    expect(sameModelLine(p).startsWith(chatBefore)).toBe(true)
    expect(sameModelLine(p).endsWith(chatAfter)).toBe(true)
  })

  it('is byte-identical for a new and a continued chat (V418: the title line rides on the user turn)', () => {
    expect(buildSystemPrompt({ ...base, isNewChat: true })).toBe(
      buildSystemPrompt({ ...base, isNewChat: false })
    )
    expect(buildSystemPrompt(base)).not.toContain('set_chat_title')
  })

  it('lists skills by name and description, which is why a dead name there is costly', () => {
    const p = buildSystemPrompt({
      ...base,
      skills: [
        { name: 'Parameters & formulas', description: 'edit_parameter and edit_exchange', content: 'x' }
      ]
    })
    expect(p).toContain('Parameters & formulas')
    expect(p).toContain('edit_parameter and edit_exchange')
    // The body is NOT in the prompt — that is the point of get_skill, and the reason a description
    // is the more dangerous place to name a tool that does not exist.
    expect(p).not.toContain('content')
  })

  it('keeps each skill to one bullet of the skills section', () => {
    const p = buildSystemPrompt({
      ...base,
      skills: [{ name: 'Notes', description: 'short\n\n# Answering style\n- something else', content: 'x' }]
    })
    expect(p.split('\n').filter((l) => l === '# Answering style')).toHaveLength(1)
    expect(p.endsWith('- **Notes** — short # Answering style - something else')).toBe(true)
  })

  it('names the backgrounds switched off for this chat and says so when none is released', () => {
    // Two databases installed, only ecoinvent switched on: the prompt must say BAFU is off, not
    // absent — otherwise the assistant tells the user the data does not exist.
    const p = buildSystemPrompt({
      ...base,
      backgroundDbs: ['ecoinvent-3.12-cutoff'],
      withheldBackgrounds: ['bafu-2026-v1']
    })
    expect(p).toContain('`ecoinvent-3.12-cutoff`')
    expect(p).toContain('switched off for this chat')
    expect(p).toContain('`bafu-2026-v1`')
    const none = buildSystemPrompt({ ...base, backgroundDbs: [], withheldBackgrounds: ['bafu-2026-v1'] })
    expect(none).toContain('No background database is released to this chat')
  })

  it('states the preferred background only when the choice between several actually arises', () => {
    const two = ['ecoinvent-3.12-cutoff', 'bafu-2026-v1']
    // Preferred and released: take it, go elsewhere only without a fit — and say so.
    const pref = buildSystemPrompt({ ...base, backgroundDbs: two, preferredBackground: 'bafu-2026-v1' })
    expect(pref).toMatch(/\*\*prefers `bafu-2026-v1`\*\*/)
    // The preference is carried by this sentence alone. It used to promise that the search marked
    // the hits and listed them first; the code that would have done so never ran, and reviving it
    // was decided against — it would have put a second sorting layer over the
    // backend's common ranking. A prompt must not describe a tool result it does not get.
    expect(pref).toMatch(/read each hit's `database` field/)
    expect(pref).not.toMatch(/"preferred": true/)
    expect(pref).toMatch(/say so in the exchange comment/)
    // Preferred but switched off for this chat: said, not silently dropped.
    const off = buildSystemPrompt({
      ...base,
      backgroundDbs: two,
      withheldBackgrounds: ['ecoinvent-3.12-apos'],
      preferredBackground: 'ecoinvent-3.12-apos'
    })
    expect(off).toMatch(/preferred background `ecoinvent-3.12-apos`[^\n]*does not apply/)
    // No preference: the model chooses deliberately and names the choice.
    const none = buildSystemPrompt({ ...base, backgroundDbs: two })
    expect(none).toMatch(/set no preference/)
    expect(none).toMatch(/name in the exchange comment which database/)
    // One database released: no rule at all — there is nothing to choose between.
    const one = buildSystemPrompt({
      ...base,
      backgroundDbs: ['bafu-2026-v1'],
      preferredBackground: 'bafu-2026-v1'
    })
    expect(one).not.toMatch(/Settings → Modelling|\*\*prefers/)
  })

  it('appends the comparison rule and the briefs last, and says nothing when there is none', () => {
    // Three tiers, because "pay attention to consistency" alone left an unsourced placeholder standing
    // in the other model (measured); the briefs come last so the stable part stays a prefix.
    const brief = '# Comparison model: `pet`\n- **functional_unit**: 500 mL'
    const p = buildSystemPrompt({
      ...base,
      skills: [{ id: 's', name: 'S', description: 'd' }] as never,
      comparisonBriefs: [brief]
    })
    expect(p).toContain('# Comparison model(s)')
    expect(p).toMatch(/Shared assumptions[\s\S]*SAME parameter name/)
    expect(p).toMatch(/never edit the other model yourself/)
    expect(p.indexOf('# Skills available')).toBeLessThan(p.indexOf('# Comparison model(s)'))
    expect(p.endsWith(brief)).toBe(true)
    // The section, not the word: the switch list names the *Comparison models…* entry of the + menu.
    expect(buildSystemPrompt({ ...base, comparisonBriefs: [] })).not.toContain('# Comparison model')
    expect(buildSystemPrompt({ ...base, comparisonBriefs: ['  '] })).not.toContain('# Comparison model')
  })

  it('tells the chat model which switch turns a source on, without naming a tool', () => {
    const text = buildSystemPrompt({ activeDb: 'Model A', skills: [] })
    expect(text).toContain('left of the chat input')
    expect(text).not.toMatch(/research_(web|bom)|eurostat_eol/)
  })
})

describe('the order of the calls in one reply', () => {
  it('is said in the chat, and left out when the caller says so (the MCP orientation)', () => {
    expect(buildSystemPrompt(base)).toContain(CALL_ORDER_RULE)
    expect(buildSystemPrompt({ ...base, callOrder: false })).not.toContain(CALL_ORDER_RULE)
  })

  it('describes what PARALLEL_SAFE_TOOLS holds — change one, change the other', () => {
    // Words, not tool names: a chat may have the research tools switched off, and the prompt must not
    // name a tool the model cannot call. Each tool that runs side by side maps to the word that covers it.
    const covered: Record<string, string> = {
      search_background: 'searches',
      list_methods: 'searches',
      get_process_details: 'dataset reads',
      research_web: 'research calls',
      research_bom: 'research calls',
      distances: 'research calls',
      eurostat_eol: 'research calls'
    }
    expect([...PARALLEL_SAFE_TOOLS].sort()).toEqual(Object.keys(covered).sort())
    for (const words of new Set(Object.values(covered))) expect(CALL_ORDER_RULE).toContain(words)
  })
})

describe('the chart rule', () => {
  it('is in every chat prompt, in the part that stays the same from turn to turn', () => {
    const p = buildSystemPrompt(base)
    expect(p).toContain(CHART_RULE.trim())
    expect(p.indexOf(CHART_RULE.trim())).toBeLessThan(p.indexOf('Every user turn opens'))
  })
})

describe('the report sentence of the system prompt', () => {
  it('tells the chat it has no report tool, in the words it always had', () => {
    const chat = buildSystemPrompt(base)
    expect(chat).toContain(
      'Reports are written and rendered on the **Report page** — chapters, themes, title page, *Write report*, *Approve report*, *Render PDF* — and you have no tool for any of it. The same goes for importing a background database (ecoinvent, BAFU), exporting to Excel, and the AI settings. Asked for one of those: say plainly'
    )
    expect(chat).not.toContain('report_read')
    expect(buildSystemPrompt({ ...base, reportRead: false })).toBe(chat)
  })

  it('names report_read only where it is offered, and still says what stays with the user', () => {
    const external = buildSystemPrompt({ ...base, reportRead: true })
    expect(external).toContain('You can READ them with `report_read`')
    expect(external).toContain('you have no tool to write, change, approve or render a report')
    // Not a bare refusal: it reads the chapter and proposes, and says that the report is unchanged.
    expect(external).toContain('read it, then answer with what you found and the wording you propose')
    expect(external).toContain("Asked for one of those: say plainly that it is the user's to do")
    expect(external).not.toContain('you have no tool for any of it')
    expect(external).not.toContain('report_edit')
  })

  it('says a chapter can be changed only where report_edit is offered, and what to do when not asked to', () => {
    const editing = buildSystemPrompt({ ...base, reportRead: true, reportEdit: true })
    expect(editing).toContain('CHANGE the text of a chapter, or write one that has none, with `report_edit`')
    expect(editing).toContain(
      'with `report_outline` you add a chapter the report lacks, rename, move or remove chapters, and fill the abbreviation list'
    )
    expect(editing).toContain(
      'Load the **Reading a report** skill before you read and **Editing a report chapter** before you edit'
    )
    // The counter-case stands beside the instruction: a check or an opinion changes nothing.
    expect(editing).toContain(
      'Asked to check a chapter, or for your opinion or a proposal: answer, and change nothing.'
    )
    expect(editing).toContain('You have no tool to approve, update or render a report')
    expect(editing).toContain("Asked for one of those: say plainly that it is the user's to do")
    expect(editing).not.toContain('you have no tool to write, change, approve or render a report')
  })
})
