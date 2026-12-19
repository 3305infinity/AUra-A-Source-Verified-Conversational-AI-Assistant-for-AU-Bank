# Embeddable widget — architecture notes

**Nothing here is deployed.** This directory holds the seam that keeps a future
embeddable AUra widget possible, and documents what still has to be solved. No
public loader script, no build target and no hosting are part of this phase.

## What already makes the widget possible

The chat surface is deliberately split so the widget can reuse it without
forking:

| Layer | File | Owns |
|---|---|---|
| Transport | `src/lib/api/` | URL, auth token, timeouts, error mapping |
| Conversation state | `src/features/chat/useChat.ts` | messages, in-flight request, retry |
| Presentation | `src/features/chat/ChatView.tsx` | transcript + composer, **no state** |
| Grounded answer | `src/features/answer/` | claims, citations, conflicts, limits |
| App shell | `src/App.tsx` | sidebar, routing, responsive layout |

`ChatView` takes everything as props and holds no state of its own, so the
widget supplies its own shell — a launcher button and a panel — and reuses the
same conversation and answer components. `WidgetChat.tsx` is that composition,
kept here rather than in `features/` so widget-only concerns never leak into
the main application.

## What is deliberately unsolved

These are the real problems, and none of them is a frontend detail:

1. **Style isolation.** The app ships global Tailwind CSS. Injected into a
   host page it would both inherit and leak styles. The widget needs a shadow
   root with its own stylesheet, which means a separate build entry that
   inlines CSS rather than emitting a `<link>`.

2. **Authentication.** The main app authenticates as a signed-in user. A
   widget on a public marketing page has no such session. This needs a product
   decision — anonymous access with its own tenant and rate limit, or no public
   widget at all. The backend has no anonymous path today: every `/api/v1`
   route depends on `CurrentUser`.

3. **CORS.** The widget would call the API from the *host site's* origin, which
   is not in `AURA_CORS_ORIGINS`. Every embedding origin has to be added to
   that allowlist, which does not scale, or the widget must call a dedicated
   public endpoint instead. The backend has no wildcard fallback by design
   (Phase 0, SEC-08) and should not grow one.

4. **Bundle size.** The app pulls in `react-router-dom` and `react-markdown`.
   A widget does not need routing at all.

Until 2 and 3 have answers, a widget cannot ship — they are not work that can
be done in this directory.
