---
name: explainer
description: Use when the user wants an interactive page that explains an idea, a formula, or how a result depends on the numbers behind it, or wants to change or check such a page, in a research-kit project.
---

# Explainer pages

An explainer is one HTML file that answers one question in a few steps. Each step has a picture and a few sentences, and in most steps the reader drags a part of the picture and watches the results change. The page computes the results itself, so this skill is for ideas with formulas, such as how large a sample must be, or what clustering does to a standard error.

## Is it this skill?

- **One fixed picture makes the point:** use `/kit:figures`.
- **The user asks what the paper's results would be under another analysis choice:** this skill can't show that, since only running the analysis again gives those results. Tell the user so. Never put a guessed or interpolated result on a page.

## Make a page

1. **Plan.** Write no code yet. Show the user the plan in chat, following "What a good page does" below, and wait for approval:
   - the question, the main point in one sentence, and who will read the page;
   - each setting the reader can change, with its starting value, its range, and the source of the starting value;
   - each idea or symbol that the reader needs and may not know, and the step that explains it;
   - each step in a line or two: the title, the picture, what the reader drags, what changes, and what stays the same and why;
   - what the page assumes.

   Choose the pictures from the figures catalogue (`/kit:figures` lists the tasks):
   ```
   "${CLAUDE_PLUGIN_ROOT}/bin/kit" figures.py candidates --project "${CLAUDE_PROJECT_DIR}" --task <task> --medium any
   ```
2. **Build.** Start the page:
   ```
   "${CLAUDE_PLUGIN_ROOT}/bin/kit" explainer.py new <name> --project "${CLAUDE_PROJECT_DIR}"
   ```
   This writes `notes/explainers/<name>.html`, a small page that already works, and a check script next to it. It also prints the path of a finished example. Read the example in full first. Then:
   - Replace the object `PAGE` with your own (see "The object `PAGE`"). Leave the kit's part, between the marker lines, as it is.
   - Write the check script. It computes the same results another way: from the definition, case by case, or with the project's own function or a package. A copy of the page's formula checks only the typing.
3. **Check.**
   ```
   "${CLAUDE_PLUGIN_ROOT}/bin/kit" explainer.py check <name> --project "${CLAUDE_PROJECT_DIR}" --out <scratch folder>
   ```
   It compares the page's results with the check script's over the settings' ranges, and drags every control in a browser, by mouse and by touch. Fix each finding and run it again. Then open every image it lists, and ask of each step whether the picture shows what the title says. When a formula is an approximation, or you derived it yourself, also simulate it in your scratch folder and compare.
4. **Show the page.** Give the user the file's path to open in a browser, and say what was checked and what wasn't. The sentences on the page are prose, so later changes to them need the user's approval too.
5. **Commit** the page and its check script once the user approves the page.
6. **Publish only when the user asks for it in this conversation,** as a private claude.ai page. The last line of the check says whether the project allows publishing. When it doesn't, tell the user that `publish_pages` in `.claude/research.yml` turns it off, and don't publish.

## What a good page does

- **The first step shows the main point before the reader drags a control.** Most readers never use one (`"${CLAUDE_PLUGIN_ROOT}/bin/kit" which idiom change`).
- **Each step has one main picture and adds one idea.** Its title is a claim that the picture shows. A picture from an earlier step stays while the reader still needs it.
- **The reader drags a part of the picture:** a curve, the end of a bar, a point on a line. The handle is in the view that it changes.
- **At least one step draws the main result over the whole range of a setting,** as a line with the reader's own value marked on it.
- **The start stays visible** as a dashed copy once the reader has changed a setting.
- **A view that a control leaves alone says so,** with the reason, in the step's text.
- **The last step has a control for every setting.** Its text says which control changes which setting, and lists what the page assumes.
- **Each background idea is explained where it first appears:** what it is, why the question needs it, and which direction is better for the reader's question. When the direction doesn't matter, the text says so. A symbol with its value doesn't explain the idea.
- **A formula comes after the picture it explains.** The text says what the formula describes, which part of the picture each of its parts is, and where it comes from, and defines every symbol.
- **A color means one thing on the whole page.**
- **The text has few numbers.** When the point is how a result changes, draw the line instead of listing values.

## The object `PAGE`

| Field | What you write |
|---|---|
| `title`, `note` | The question; a line that says where the numbers come from |
| `about` | `question`, `takeaway` (the main point) and `reader`, as the user approved them. The page doesn't show them. They tell the next session what the page is for |
| `colors` | What each color means here: `{ worth: "green" }`. The kit has blue, orange and green, which color-blind readers can tell apart |
| `settings` | For each setting: `name`, `start`, `from`, `to`, `step` (what an arrow key adds), `whole: true` for whole numbers, and `source` |
| `results(values)` | Every number that the page shows or draws from. All formulas are here |
| `show` | For each setting and result that the page writes, a function that writes it, with its unit |
| `views` | For each view: `draw(place, state)`, which returns the drawing, and `hover(x, y, place, state)`, the text at a point, if it has one |
| `controls` | For each handle: its `view`, `color` and `label`; `at(place, state)`, where the handle is; and `set(x, y, place, state)`, the settings for a place |
| `steps` | For each step: `name`, `title`, `html`, `controls`, and `layout(width, narrow)`, the picture's height and each view's place |

- **`source`** is `"made up"`, a citation key, a sentence, or a number of the paper: `{ macro: "NumSchools" }`. With a macro, the check fails when the paper's number no longer matches the start. Add `is: "<result>"` when the number is a result and not the setting itself, and `times: 0.01` when the paper prints a percentage and the page uses a share.
- **`state`** has `values`, `results`, `say` (each number as `show` writes it), `show` (to write a number for another place, such as the one under the mouse), `was` (the same three at the start), and `at({ setting: value })`, the results with that setting changed, for drawing a line over a range.
- **A control in a step** has `sets` (its settings), `drag` (`"x"`, `"y"` or `"xy"`), `changes` (the views that change) and `same` (each view or result that stays, with the words of the step's text that give the reason).
- **Numbers in the text** are `<b data-v="name"></b>`, which the page fills in. A number that no setting changes has `class="fixed"`. A step's title has no number, since the page can't fill one in there.
- **Draw with the helpers:** `kit.line`, `path`, `area`, `bar`, `box`, `dot`, `text` and `tick` (an axis label). A label with a number that no setting changes, such as "95% interval", needs `{ fixed: true }`. `kit.before(...)` goes around the dashed copy of the start.

## Change a page

1. Read the page and its `about` first.
2. A change to the main point, the settings or the steps goes back to the plan. Show any new sentence before you put it in.
3. Run the check again, look at the images, and show the user the page before the commit.

When the check says that a start no longer matches the paper, change the `start`, and read every sentence on the page again: a claim that was true at the old value may not be true at the new one.

## Done when
- [ ] The user approved the plan before any code, and the finished page.
- [ ] `explainer.py check` has no findings, and you looked at every image it listed.
- [ ] The page and its check script are committed.

## Stop and ask
- The page would need a result that no formula gives.
- `explainer.py` exits 2. Without Chrome or Chromium, most of the check can't run: tell the user that the page wasn't tested, and don't call it finished.
- A formula and the check script disagree, and you can't show which one is wrong.
- The user asks to publish a page with results or data from the paper: say what the page would make visible, and to whom, before you publish it.
