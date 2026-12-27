# Todo extras: review plan

## Summary
Two small additions to the throwaway `examples/todo` page, built in parallel by two helpers: a dark theme and a "tasks left" counter.

## What you will get
- Dark colours when the browser prefers dark mode.
- A "N left" line that updates on add, done and delete.

## What will be built
| Part | What it does | Size | Built by |
|---|---|---|---|
| Dark theme | CSS-only dark colours in the style block | S | a fast helper |
| Counter | Shows not-done tasks, updated by the script | S | a fast helper |

## How it fits together
```mermaid
flowchart LR
A["index.html style"] --> C["Page"]
B["index.html script"] --> C
```

## Key code changes
Counter update, called after add, toggle and delete:
```js
const upd=()=>c.textContent=l.querySelectorAll('li:not(.d)').length+' left';
```

## How it gets built
```mermaid
flowchart LR
S["Start"] --> A["Dark theme"]
S --> B["Counter"]
A --> D["Check"]
B --> D
```

## Decisions you can change
Theme: follows system preference (default) | manual toggle button

## Risks
Both helpers edit one file at once; they touch separate regions with small edits, and I check the result.

## Out of scope
Persistence, filters, tests.

## How we will know it works
Counter changes on add, click and right-click delete; dark colours show in a dark-mode browser.

## Rough time and cost
A couple of minutes, small cost (rough).
