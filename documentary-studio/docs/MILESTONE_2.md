# Milestone 2 — Research & Script: report

## Completed functionality

### AI provider layer (`ai/`)
- `LLMProvider` interface (text or schema-validated JSON). Providers run in background threads.
- **No AI (manual mode)** is always available, and every step works without AI.
- **Claude API** uses the official `anthropic` SDK (default model `claude-opus-5-5`). It runs with adaptive thinking
  and JSON-schema structured output. If Claude declines a request, the API re-runs it on another Claude model
  (`fallbacks: "default"`). Responses are streamed so long scripts don't time out, and errors are shown in plain words.
- **OpenAI / compatible API** (paid), and **Ollama** for a free local model on your own GPU.
- Settings → **AI providers**: add, edit, remove, set the default, test the connection. Each provider shows its
  cost. API keys are stored in the **Windows Credential Manager** (`keyring`), never in the database or in files.
  If no secure store exists, saving a key fails with a message instead of falling back to plain text.

### Research engine (`research/`)
- **Wikipedia** search and article import (en/tr/de/fr/es) through the official API. The revision date is stored,
  and the source is labelled as an encyclopedia, not a primary source.
- **Web page import**:
  - respects robots.txt;
  - does not get past logins or paywalls, and says so clearly;
  - size limit;
  - extracts readable text and citation metadata (author, publisher, publication date).
- **Manual sources**, with pasted text.
- The type of each source is detected from its domain (official, scientific, government, museum, news,
  encyclopedia, other) and gives a reliability score you can change.
- The text of each source is kept as a snapshot file in `Sources/`.
- **Fact extraction**:
  - *With AI*: every fact must come with an excerpt copied word for word from the source. Facts whose excerpt is
    not actually in the stored text are **discarded automatically**, which is the safeguard against invented facts.
  - *Without AI*: sentences that contain dates or quantities become candidates.
  - Nothing is ever approved automatically.
- Fact review: approve or unapprove, edit, delete, and set the verification state (verified, single source,
  uncertain, contradicted).
- **Consistency check**: finds similar statements with different years (possible contradictions) and the same
  statement in different sources (corroboration). You confirm before any status changes.

### Script & scenes (`script/`)
- A readable **script text format**: `## Scene` headings, with optional `[presenter: …]`, `[visuals: …]`,
  `[keywords: …]` and similar lines under each heading. Text without headings is split into scenes automatically.
  The full-script editor and the scene editor stay in sync.
- **Editing the script preserves linked data.** Re-applied text is merged into the existing scenes by
  title/narration similarity, so each scene keeps its ID and anything linked to it. Scenes that are removed but
  have media or recordings are **archived** (and can be restored), never deleted. Scene numbers are never reused.
- If an approved scene's narration changes, it goes back to draft and needs approval again.
- **A version is saved automatically** before every bulk change (AI generation, applying text, restoring), and
  any version can be restored.
- **Generate with AI** writes the script only from *approved* facts:
  - the target word count comes from the duration × narration speed;
  - the presenter placement follows the mixed style;
  - each scene gets visuals, search keywords, footage types, on-screen text and graphics, and cites the facts it
    uses;
  - fact IDs the AI invents are dropped.
- **Create outline** (no AI): opening, chapters with the approved facts grouped chronologically, and closing.
- Scene editor: all the fields from spec §7, live word count and duration estimate, keyword suggestions (no AI),
  picking which facts a scene cites, add / reorder / remove / restore, approve / approve all, saving automatically
  when you switch scenes.
- Total estimated length vs. target, shown on the page and on the dashboard.

### Database
- Schema **v2** migration: `scenes.archived`, `research_items.excerpt`, `sources.origin`. Milestone 1 projects are
  upgraded automatically when opened, after the usual backup. This upgrade is tested.

## Tests
**53 passed** (up from 29), and `ruff check` is clean. The new tests cover:
- provider config and key storage;
- the Claude request shape (thinking, effort, schema, fallbacks, refusal handling);
- Wikipedia and web import through a mocked network, including the robots.txt block and the paywall refusal;
- heuristic and AI fact extraction, with untraceable facts discarded;
- consistency detection;
- script parsing and rendering both ways;
- merging that keeps links (archiving, scene numbers not reused, approval reset);
- outline, AI generation (invented IDs dropped), and versions;
- the v1→v2 migration;
- an offscreen UI test from research to an approved scene.

## Limitations
- None of the network providers (Wikipedia, real web pages, Claude, OpenAI, Ollama) has been called for real
  here, because this development environment has no access to them. They are tested against mocked responses that
  follow the official API formats.
- General web search (finding pages, as opposed to importing a known URL) is not included. There is no free,
  keyless search API whose terms allow this. Options are listed in ARCHITECTURE §E; the recommended route is
  Claude Desktop through MCP (Milestone 8).
- Fact extraction reads HTML pages and plain text. PDFs are not supported yet; paste their text into a manual
  source.
- The consistency check is heuristic: it compares years and word overlap. It suggests; it doesn't decide.
- Still not run on Windows itself (see Milestone 1).

## Update 0.5.1: Research assistant

After the first real use, the Research page was hard to start with:
- it offered only the manual tools;
- a refused Wikipedia request showed "Check the API key in Settings", even though Wikipedia needs no key.

![Research assistant](screenshots/18_research_assistant.png)

**Research assistant** (top of the Research page): enter the **topic** and, optionally, a **focus** (questions
or angles), then choose one of two ways:

1. **Research automatically (free, no key):**
   - The app searches Wikipedia itself: in the project's language, plus English for other languages. It uses the
     topic and each part of the focus as a search.
   - It adds the best new articles (4 by default), and skips lists and disambiguation pages.
   - It pulls out the facts: with the AI provider if one is set up, otherwise rule-based.
2. **Claude on claude.ai (no API key, uses your normal subscription):**
   - **Copy prompt & open Claude** copies a detailed prompt and opens claude.ai. The prompt contains the title,
     topic, focus, audience, style, length in words, language, and the sources the project already has.
   - In Claude: paste the prompt, send it, and copy Claude's whole answer.
   - **Paste Claude's answer…** imports it:
     - **Sources:** each source page is opened (robots.txt respected) and its text kept in the project.
     - **Facts:** a fact counts as **confirmed** only if its quoted words are really on that page. Otherwise it
       is marked *uncertain* (e.g. a paywalled page or an invented quote).
     - **Narration:** Claude's draft is saved for the next step.
   - Importing the same answer twice adds nothing twice.

Nothing is approved automatically:
- **Approve confirmed facts (N)** approves, in one click, the facts whose wording was found in their source.
  Read them first: "confirmed" means the quoted words are on the source page, not that the sentence is perfect.
- Single facts can still be approved or rejected in the table.

**Next: write the narration →** writes the narration and opens Script & Scenes. It uses the best way available:
1. Claude's narration draft from the pasted answer;
2. otherwise the configured AI provider, from the approved facts;
3. otherwise a **draft from the approved facts** (no AI). It is built from the facts' own sentences in time order,
   grouped into chapters, with a short opening and closing to rewrite in your own words. Nothing is added to the
   facts, and uncertain facts are introduced with "According to some sources".

The current script stays available under *Versions*. Scenes with recordings or media are kept.

**Error messages:**
- Only services that use a key (Pexels, Pixabay) mention the API key.
- A refusal from Wikipedia now explains that it needs no key but asks apps to identify themselves (Settings →
  *Web research contact*).
- Other websites: "refused automated access… add the source manually".

The Windows build's self-check now also makes a real Wikipedia request. It showed that **Wikipedia refuses
requests without a contact address (HTTP 403)**; that, not an API key, was why the Wikipedia search failed.
Since 0.5.2:
- **Asking once:** the first time Wikipedia refuses, the app asks once for an e-mail address, saves it in
  Settings → *Web research contact* and retries. The address is sent only to Wikipedia and to websites you import
  pages from.
- **Identification format:** the app's identification follows Wikimedia's User-Agent policy:
  `DocumentaryStudio/version (contact; …) httpx/version`.

Tests: 127 passed. The new tests cover:
- the answer parser and the prompt;
- the import with real quote checks (a confirmed quote, an invented quote, a paywalled page, a fact without a
  source, importing twice);
- all three narration paths;
- automatic research;
- the error messages;
- the whole flow on the page;
- a Wikipedia refusal: the app asks for the contact once and retries.
