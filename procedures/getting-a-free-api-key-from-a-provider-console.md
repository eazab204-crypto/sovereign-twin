---
name: Getting a free API key from a provider console
when: a job needs a model or service key and the provider offers a free tier without a card
source: work done with him on 2026-12-21 (Groq, free tier, no card)
updated: 2026-12-21T18:33:37Z
---

## Steps
1. Read the sign-in email he named first: the link inside it is single use and expires.
2. Open the provider console, sign in with the email he approved, and stay on the free tier - no card, no trial that bills.
3. Create the key inside the default project and copy it once; the console will not show it again.
4. Save it in the vault under a name that says whose key and what for, then ask for the sandbox copy.
5. Test it with one real call before wiring it into anything.
6. Write down the account, the email it was made on, and the limits the provider states.

## Traps
- The magic link is consumed by the first click, including a preview; request a new one rather than reusing it.
- A provider's model names change: a 404 means that name is dead, not that the key is wrong. Check the model list before blaming the key.
- A free tier answers 429 or 503 when it is saturated. That is a limit, not a broken key - read the number in the message and wait the time it names.

## Done when
- one real call came back with an answer
- the key is in the vault and the account and its limits are written down
