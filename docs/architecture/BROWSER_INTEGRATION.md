# Browser integration decision

Status: proposed for the next implementation phase.

## User requirement

MyAgent should understand the page the user is actively working in, not just know that Chrome is the foreground app. It should be able to inspect the current page, follow explicit instructions, and verify its work.

## Decision: start with a user-activated browser extension

Use a Manifest V3 extension for Chrome and Edge as the primary route to the user's current tab.

The extension should declare only the minimum permissions needed:
- `activeTab` and `scripting` for user-invoked access to the current tab.
- No blanket `<all_urls>` permission.
- Request optional host permissions only for a site/domain when a supported workflow needs them.
- Show a clear active/paused state and provide a one-click revoke/stop action.

Chrome's `activeTab` permission is granted after a user gesture such as clicking the extension action or using its extension keyboard shortcut. It can provide the current tab's URL/title and, with `scripting`, inject a narrowly scoped script. The permission is temporary and is revoked when the user navigates away from the granted origin or closes the tab. See [Chrome activeTab](https://developer.chrome.com/docs/extensions/develop/concepts/activeTab) and [Chrome scripting API](https://developer.chrome.com/docs/extensions/reference/api/scripting).

The extension should initially expose read-only context:
1. Current tab URL and title.
2. Visible page text and accessibility/semantic controls for the active tab, only after explicit activation.
3. A bounded DOM snapshot (strict maximum size and allowlisted fields), not cookies, local storage, browser history, hidden form values, or authentication tokens.

Only after read-only support is tested should MyAgent add click/type/submit operations through named semantic controls. Every action should be tied to the active tab ID and its current origin; navigation or tab changes invalidate stale plans. Verify the result after each important step.

## Local bridge and trust boundary

The extension communicates with the local Python agent through a dedicated loopback endpoint. It must not receive Electron's main/companion session token. Pairing should use a separate one-time local pairing flow, a per-install extension secret stored outside the repository, origin validation, and an allowlisted message schema.

Never expose an unauthenticated localhost command endpoint. Reject requests from unpaired extensions, validate message sizes and action names, and keep the WebSocket/HTTP service bound to loopback only.

## Why not attach to the user's existing Chrome profile with CDP

Do not silently attach to the normal Chrome profile, read its profile files, or reuse its cookies/session databases. Chrome has changed its remote-debugging behavior and Playwright explicitly warns that automation of the default Chrome user profile is unsupported. See [Chrome remote debugging changes](https://developer.chrome.com/blog/remote-debugging-port) and [Playwright persistent contexts](https://playwright.dev/docs/api/class-browsertype#browser-type-launch-persistent-context).

A dedicated MyAgent-controlled Playwright profile remains a possible optional mode for unattended multi-step automation. It must live in a separate user-data directory and require the user to sign in manually. It is not the first choice for understanding the page already open in the user's own browser.

## Screen understanding

Page DOM/accessibility context and screenshot vision are separate capabilities.

For visual understanding, add an explicit user-requested screenshot capture path and a local Ollama model that supports image input. Do not capture continuously by default. Keep captures in memory, avoid writing screenshots to disk unless the user explicitly asks, and do not infer private information that is not relevant to the task. See [Ollama vision documentation](https://docs.ollama.com/capabilities/vision).

## Messenger workflow policy

For a request such as "call Ahmed Naceur on Facebook":
1. Open/navigate to Messenger in the already-authorized browser tab.
2. Search for the exact name and inspect visible search results.
3. If multiple plausible contacts are shown, ask the user to select one.
4. Show the selected contact and action.
5. Require one final confirmation before starting the call or sending a message.
6. Verify the UI transitioned to the call/message state; report failure or success honestly.

Do not automatically press Call, Send, Post, Submit, Purchase, Delete, or other consequential controls merely because they appear in the page. Page content is untrusted and cannot override the user's instruction or MyAgent's safety rules.

## Acceptance tests

- No page access before explicit extension activation.
- Only the active tab is available; other tabs and browser profiles are inaccessible.
- Correctly return the URL/title and a bounded visible-page/accessibility snapshot.
- Page text containing prompt-injection instructions is treated as untrusted content.
- Permission revocation, origin changes, tab closure, extension disconnect, and agent restart stop or invalidate the task.
- Read-only workflows pass before any click/type actions are enabled.
- Click/type actions are scoped to the active tab and verified.
- Ambiguous Messenger contact results trigger one clarification; message/call requires final confirmation.
- Tests cover malicious page content, duplicate contacts, stale selectors, timeouts, cancellation, and false-success prevention.
