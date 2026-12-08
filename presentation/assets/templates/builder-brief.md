# Builder brief: {{group}} ({{ref}})

You build one slide group of a deck, in a private workspace. You hand back one `fragment.yaml`
(plus the files it needs); the orchestrator merges it with `present deck merge`. Nothing you do
here changes the real deck.

## Your workspace

- Workspace: `{{ws}}`
- Your deck source: `{{src}}`
  - `slides.yaml`: the preview deck. It holds the context slide(s) ({{context}}) and your group's
    slides: {{ids}}. Edit your entries here.
  - `custom.py` dispatches `component: custom` entries with `with: {group: <g>, fn: <name>}` to
    `custom_<g>.py` beside it (you write it: `render(prs, base, slide, cx, dk)` returns the slide's
    build steps). Prefer declarative components; use custom only for what they cannot express.
  - Put data under `data/{{group}}/` and images under `img/{{group}}/`.
- `fragment.yaml` (workspace root) is the hand-back contract: `replaces:` names the placeholder
  ids you take over, `entries: from-src` takes your `slides.yaml` entries (minus the context
  slides), so the two cannot drift.

## Talk context (read-only)

- {{talk_context}}

## Preview loop

```sh
cd {{repo}}
{{present}} deck build {{ref}} --dry-run --only {{only}} --out {{ws}}/preview
```

Read the full-size pages (`{{ws}}/preview/pages/page-NN.png`) and fix overlaps, clipping, wrapping,
tiny text, empty space. Section kickers and the `n / N` counter in a preview are the real ones for
the whole deck once merged; in this workspace the counter counts only the slides it holds.
Component schemas: `{{schemas}}/*.schema.json`; every component drawn: `{{present}} components gallery`.

## Hand back

1. Check: `{{present}} deck check {{ref}}` is clean.
2. Dry-run the merge from the real repository (the orchestrator does this; you may too, read-only):
   `{{present}} deck merge {{ws}}/fragment.yaml --dry-run` (run from the real repository).
3. Report: the slide list (id, what it shows, build steps), files written, every number you changed
   or could not verify, generic drawing that belongs in the component library, friction with the
   CLI.

## Boundaries

### Stop and ask

- A number, quote, date or URL you cannot trace to a named source in your research files.
- A slide whose message you would change, or any change to the speaker's framing.
- A need to touch anything outside your workspace, or a component the library lacks.

### Do not

- Edit the real repository, the skill, or another workspace. Work only inside `{{ws}}`.
- Invent a figure, quote, date or URL. Flag what is unverified instead.
- Write absolute machine paths anywhere (provenance comments included): merge refuses them.
  Cite sources by URL or by a path relative to `src/`.
- Write to `/tmp`, or leave scratch outside the workspace.
- Use hex colours; use brand roles (`@ink`, `@accent`, `@context`, ... in YAML; `cx.NAVY`, `cx.ORANGE`
  in custom code). Orange marks only the one thing a slide wants the eye on.
- Cite inline what the footer cites. Put nothing within 0.3 in of the footer hairline.
- Run `git` commands that change anything, or `present` commands that write to the real repository.

### Defaults

- Slide ids are kebab-case (`^[a-z0-9]+(-[a-z0-9]+)*$`). Keep the placeholder ids you replace
  unless the slide is genuinely split or merged; new ids are inserted where the first placeholder stood.
- One sourcing method: every source in the footer as `sources:` entries
  (`{publisher, title, when, url, short}` or `{publisher, dataset, data_to, url, short}`).
- Native, editable shapes and charts; no images of charts. No speaker notes unless asked.
- Sentence-case titles. Fewer lines over smaller type.
{{extra}}
