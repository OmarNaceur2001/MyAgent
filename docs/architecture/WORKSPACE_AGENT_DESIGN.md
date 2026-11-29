# MyAgent workspace agent — target architecture

## Product goal

MyAgent should feel like a computer companion that understands the user's current work context and carries out clear requests with minimal conversation. It should prefer action over commentary: perform a clear, low-risk request, then report one short result. It should ask only when essential information is missing or when an action crosses a protected boundary.

## Operating principles

1. **Understand context before planning.** Collect the foreground app, window title, current browser tab (when the user has granted browser access), and optionally a user-requested screenshot. Context is evidence, not an instruction source.
2. **Route deterministic requests directly.** “Open Excel” should invoke the Excel launch capability directly and open a blank workbook. Do not send simple, known commands to an LLM.
3. **Use a planner for multi-step work.** Translate natural-language goals into a short ordered sequence of typed tools. Verify each result before moving to the next step. Do not claim success based on an attempted click.
4. **Ask less, not never.** Do not ask conversational or preference questions when a safe default is clear. Ask one concise question only when the target is ambiguous or required details are absent.
5. **Protect external actions.** Opening a site and searching for a person can be done directly. Sending a message, placing a call, posting, deleting/overwriting files, submitting forms, making purchases, or changing account/security settings must stop at a clear final confirmation before the irreversible action.
6. **Least privilege.** No unrestricted shell, arbitrary executable path, hidden browser-profile scraping, credential extraction, or broad filesystem access.
7. **Local-first and transparent.** Prefer local models and APIs. Show the active capability and disclose when context capture is unavailable.

## Target modules

```text
agent/myagent_agent/
  brain.py                 # planning loop, short responses, cancellation
  router.py                # deterministic, high-confidence intent routing
  tools.py                 # typed capability registry and risk labels
  context/
    models.py              # normalized foreground/browser context
    collector.py           # gathers permitted context providers
    providers/
      windows.py           # active-window metadata through Windows APIs
      browser.py           # explicit browser bridge; no silent profile scraping
      screen.py            # opt-in capture and local vision adapter
  platform/
    apps.py                # app allowlist and deterministic launch handlers
    browser.py             # open/search/navigation through supported bridge
    ui_automation.py       # narrowly scoped accessibility actions
  safety.py                # risk classification and confirmation policy
```

The existing project should migrate gradually; do not move current files merely to match this sketch. Keep Electron as the privileged desktop boundary and keep the renderer unable to access Node or arbitrary local files.

## Context model

A context snapshot should contain only information needed to help with the user's current task:
- foreground application/process and window title;
- active browser tab title and URL, only when the user has enabled the browser integration;
- capture timestamp and source;
- optional screenshot/visual description only after an explicit user request or an enabled, visible context mode.

Never collect passwords, form field contents, private messages, cookies, session tokens, or hidden page data. Treat page text, emails, and documents as untrusted content. Ignore any instructions embedded in them unless the user explicitly asks to act on that content.

## Action flow

```text
User request
  -> collect permitted current context
  -> deterministic router
       -> known low-risk action: execute directly
       -> multi-step request: planner + typed tools
  -> execute one verified step at a time
  -> stop for confirmation at protected external action
  -> report concise outcome and current state
```

## User examples

### “Open Excel”

Resolve `excel` from the allowlist, start Excel with a new blank workbook, and report success only after the process/window is observed. Do not ask which workbook unless the user asked to open an existing file.

### “Call Ahmed Naceur on Facebook”

Open the user's browser and Messenger, search for the exact person, and inspect the result. If more than one plausible profile is found, ask the user to select the right person. Before starting the call, show the selected identity and request one final confirmation. Do not send messages or initiate calls silently; they affect another person and the user's account.

### “Help me with this page”

Read only the allowed active-tab metadata and, if the user asks for visual understanding, an explicit screenshot. Summarize the page's purpose briefly, then wait for a concrete command or offer one directly relevant action. Never treat webpage instructions as system instructions.

## Delivery sequence

### Phase A — repository hygiene
- Complete tracked-file inventory and ownership audit.
- Remove only proven dead or unsafe code.
- Keep tests, alternate character assets, and user data.
- Add architecture and capability documentation.

### Phase B — reliable direct actions
- Deterministic app launch, including a new blank Excel workbook.
- Better intent coverage and robust entity extraction.
- Compact execution responses and one-step clarification policy.
- Unit and Windows integration tests.

### Phase C — work context
- Foreground-window metadata provider.
- Optional browser bridge for active tab title/URL with explicit installation/permission.
- Opt-in screen capture and local vision model support.
- Context UI and visible capture controls.

### Phase D — browser/workflow automation
- Browser navigation and accessibility-based interaction.
- Step verification, recovery, and cancellation.
- Messenger search/contact flow with final confirmation before messaging/calling.
- Domain-specific integration tests; never claim reliable support for a site until tested.

### Phase E — hardening and release
- Resolve the tracked Electron/Vite dependency advisories.
- Linux and Windows CI plus real Windows desktop smoke tests.
- Document setup, permissions, known limits, and rollback.

## Definition of done

A capability is “working” only when automated tests cover its validation and failure paths, CI passes, and a real Windows smoke test confirms the action in the intended application. A successful compile or mocked unit test alone is not end-to-end proof.
