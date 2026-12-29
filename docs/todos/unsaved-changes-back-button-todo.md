# Unsaved changes: guard the Back button

Status: not started. Follows PR #674.

## Problem

`useUnsavedChanges` (`ui/src/hooks/useUnsavedChanges.ts`) asks before unsaved edits are lost when
someone clicks a link, reloads or closes the tab. These still discard edits without asking:

- the browser's Back and Forward buttons
- code that calls `navigate()` directly, such as the sidebar and the search dialogs

Affected pages: Settings, invoice form, new and edit client, new and edit expense.

## Why it needs its own change

React Router's `useBlocker` catches all of these, but it only works with a data router. The app uses
`<BrowserRouter>` with `<Routes>` in `ui/src/App.tsx`.

## Plan

- [ ] Switch `App.tsx` from `<BrowserRouter>` to `createBrowserRouter` + `<RouterProvider>`. The
      existing `<Routes>` tree can stay under one catch-all route, so routes need not be rewritten.
- [ ] Rework `useUnsavedChanges` to use `useBlocker` for in-app navigation, and drop its document
      click listener. Keep `beforeunload` for reload and tab close.
- [ ] Do not block when only the query string changes: Settings switches sections with `?tab=`.
- [ ] Do not block the navigation that follows a successful save.
- [ ] Move tests that render these pages in `MemoryRouter` to `createMemoryRouter`; `useBlocker`
      throws outside a data router.

## Check before merging

- [ ] Back, Forward, sidebar, search and logout on each affected page, with and without edits
- [ ] "Keep editing" leaves both the page and the address bar unchanged
- [ ] Login redirects, protected routes, public plugin pages (`/p/...`) and plugin routes still work
