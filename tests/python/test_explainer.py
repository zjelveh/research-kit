"""Explainer pages (explainer spec section 8): the kit's template and example pass the check, and a copy with one fault
gets the finding for it."""

import json
import re
import os
import shutil
import signal
import subprocess
import sys
import tempfile
import time
from pathlib import Path

import pytest

KIT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(KIT / "plugins" / "kit" / "scripts"))
import browser  # noqa: E402
import explainer  # noqa: E402
from kitlib import KitError  # noqa: E402

needs_browser = pytest.mark.skipif(browser.find() is None, reason="no Chrome or Chromium on this computer")
PAGE, EXAMPLE = ((explainer.TEMPLATES / n).read_text(encoding="utf-8") for n in ("page.html", "example.html"))
CONFIG = """paper_dir: paper
paper_branch: main
languages: [r]
packages: {}
numbers_tex: paper/generated/numbers.tex
notation_tex: paper/generated/notation.tex
venue: undecided
lint:
  paper: {globs: ["*.tex"], baseline: .lint_baseline}
  slides: {globs: ["slides/*/*.tex"], baseline: .lint_baseline_slides}
"""


@pytest.fixture(scope="module")
def chrome():
    with browser.Browser(browser.find()) as b:
        yield b


@pytest.fixture
def project(tmp_path):
    root = tmp_path / "project"
    (root / ".claude").mkdir(parents=True)
    (root / ".claude" / "research.yml").write_text(CONFIG)
    return root


def ended(number):
    """Whether a process is gone, or only waits for its parent to read how it ended."""
    for _ in range(100):
        try:
            state = Path(f"/proc/{number}/stat").read_text().rpartition(")")[2].split()[0]
        except (FileNotFoundError, ProcessLookupError):
            return True
        if state == "Z":
            return True
        time.sleep(0.05)
    return False


def put(project, *changes, text=PAGE, script="page_check.py"):
    """A page with these replacements in its text, and its check script."""
    for old, new in changes:
        assert text.count(old) == 1, (text.count(old), old)
        text = text.replace(old, new)
    folder = project / explainer.FOLDER
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "p.html").write_text(explainer.stamped(text), encoding="utf-8")
    shutil.copyfile(explainer.TEMPLATES / script, folder / "p_check.py")
    return folder / "p.html"


def describe(chrome, path):
    chrome.open(path.as_uri() + "#1", 1200, 800)
    assert chrome.errors == []
    return chrome.js(explainer.DESCRIBE)


def tour(chrome, path, width=1200):
    return explainer.Tour(chrome, path.as_uri(), describe(chrome, path), (width,)).run()


# -- the kit's own pages ---------------------------------------------------------------------------------------------


@needs_browser
def test_a_new_page_passes(project, tmp_path, capsys):
    assert explainer.main(["new", "square", "--project", str(project)]) == 0
    assert (project / "notes/explainers/square_check.R").is_file()  # the project's language
    if shutil.which("Rscript") is None:
        pytest.skip("no Rscript for the project's check script")
    assert explainer.main(["check", "square", "--project", str(project), "--out", str(tmp_path / "out")]) == 0
    said = capsys.readouterr().out
    assert sorted(p.name for p in (tmp_path / "out").iterdir()) == [
        f"square-{k}.png" for k in ("dark", "ends", "page", "phone")
    ]
    assert "publishing: only when the user asks" in said and "note:" not in said
    assert explainer.main(["new", "square", "--project", str(project)]) == 2


@needs_browser
def test_the_example_passes(project, tmp_path, capsys):
    put(project, text=EXAMPLE, script="example_check.py")
    assert explainer.main(["check", "p", "--project", str(project), "--out", str(tmp_path / "out")]) == 0, (
        capsys.readouterr().out
    )


def test_the_example_has_the_template_s_kit_part():
    assert explainer.parts(PAGE) == explainer.parts(EXAMPLE) and explainer.STAMP in PAGE


# -- the kit's part, once --------------------------------------------------------------------------------------------


@needs_browser
def test_undo_the_switch_and_the_links(project, chrome):
    address = put(project, text=EXAMPLE, script="example_check.py").as_uri()
    values, step = (
        "explainer.cards().map(c => c.values())",
        "[explainer.step() + 1, explainer.cards().length, location.hash]",
    )
    chrome.open(address + "#3", 1200, 800)
    start = chrome.js("explainer.start")
    assert chrome.js(step) == [3, 1, "#3"]
    x, y = chrome.js(f"{explainer.KNOB}('sampled')")
    chrome.drag((x, y), (x + 100, y))
    changed = chrome.js(values)[0]
    assert changed["pupils"] > start["pupils"] and {**changed, "pupils": 30} == start
    chrome.js("document.getElementById('on-one-page').click()")
    assert chrome.js(step) == [3, 6, "#all"]
    assert chrome.js(values) == [start, start, changed, start, start, start]  # kept in its card, and only there
    assert 0 <= chrome.js("explainer.cards()[2].root.getBoundingClientRect().top") < 100
    chrome.js("document.getElementById('by-step').click()")
    assert chrome.js(step) == [3, 1, "#3"] and chrome.js(values) == [changed]
    chrome.js("document.querySelector('.undo').click()")
    assert chrome.js(values) == [start] and chrome.js("document.querySelector('.undo').hidden")
    chrome.js("document.querySelector('.next').click()")
    assert chrome.js(step) == [4, 1, "#4"]
    chrome.open(address + "#all", 1200, 800)
    assert chrome.js(step) == [1, 6, "#all"] and chrome.js("scrollY") == 0
    for i in (4, 1):
        chrome.js(f"document.querySelectorAll('nav button')[{i}].click()")
        assert chrome.js("[explainer.step(), document.querySelectorAll('nav [aria-current]').length]") == [i, 1]


@needs_browser
def test_motion_between_steps_ends_at_the_step(project, chrome):
    address = put(project, text=EXAMPLE, script="example_check.py").as_uri()
    drawn = "['ways', 'scores', 'error'].map(v => explainer.cards()[0].drawing(v))"
    chrome.open(address + "#6", 1200, 800)
    still = chrome.js(drawn)
    chrome.open(address + "#5", 1200, 800, still=False)
    chrome.js("document.querySelector('.next').click()")
    assert chrome.js("explainer.busy()")
    assert chrome.js(
        "new Promise(r => { const t = setInterval(() => explainer.busy() || r(clearInterval(t) === undefined), 30); })"
    )
    assert chrome.js(drawn) == still and chrome.errors == []


# -- what a reader can do while the page moves, with the keys, and with two fingers ------------------------------------

# Two whole settings on one handle, results that exist only for whole numbers, and a picture taller than a phone.
TWO = """
const PAGE = {
  title: "Two settings", note: "Made up.", about: { question: "q", takeaway: "t", reader: "r" },
  colors: { sum: "blue" },
  settings: {
    across: { name: "across", start: 2, from: 0, to: 10, whole: true, source: "made up" },
    up: { name: "up", start: 3, from: 0, to: 10, whole: true, source: "made up" },
  },
  results: ({ across, up }) => ({ sum: [0, 1, 2, 3, 4, 5, 6, 7, 8, 9, 10][across] + up }),
  show: { sum: v => v },
  views: { dots: { draw: (q, s) => kit.dot(20 + 20 * s.values.across, 300 - 20 * s.results.sum, { color: "sum" }) } },
  controls: {
    both: {
      view: "dots", color: "sum", label: "The dot", at: (q, s) => [20 + 20 * s.values.across, 300 - 20 * s.values.up],
      set: (x, y) => ({ across: (x - 20) / 20, up: (300 - y) / 20 }),
    },
  },
  steps: ["one", "two", "three"].map(name => ({
    name, title: `Step ${name}`, html: "<p>Words.</p>",
    controls: { both: { sets: ["across", "up"], drag: "x", changes: ["dots"], same: {} } },
    layout: w => ({ height: 1000, views: { dots: { x: 0, y: 0, w, h: 1000 } } }),
  })),
};
"""
IDLE = "new Promise(r => { const t = setInterval(() => explainer.busy() || r(clearInterval(t) === undefined), 30); })"
VALUES, CLICK = "explainer.cards().map(c => c.values())", "(q => document.querySelector(q).click())"
FOCUS = "document.activeElement.tagName"


def two(project, *changes):
    """A page with TWO as its own part."""
    a = PAGE.index("<script>\n") + len("<script>\n")
    return put(project, *changes, text=PAGE[:a] + TWO + PAGE[PAGE.index("</script>", a) :]).as_uri()


@needs_browser
def test_a_step_begins_at_the_start_whatever_happens_on_the_way(project, chrome):
    address = put(project, text=EXAMPLE, script="example_check.py").as_uri()
    use, change = "explainer.cards()[0].use", '{"schools": 30, "pupils": 77, "alike": 0.4}'
    for way in ("resize", "switch"):
        chrome.open(address + "#4", 1200, 800, still=False)
        start = chrome.js("explainer.start")
        chrome.js(f"{use}({change})")
        chrome.js(f"{CLICK}('.next')")
        assert chrome.js("explainer.busy()")
        if way == "resize":
            chrome.ask("Emulation.setDeviceMetricsOverride", width=1000, height=800, deviceScaleFactor=1, mobile=False)
        else:
            chrome.js(f"{CLICK}('#on-one-page')")
        assert chrome.js(IDLE) and chrome.js("explainer.step()") == 4
        assert all(v == start for v in chrome.js(VALUES)), way
    assert chrome.errors == []


@needs_browser
def test_whole_settings_stay_whole_on_the_way_and_an_error_does_not_stop_the_page(project, chrome):
    chrome.open(two(project) + "#1", 1200, 800, still=False)
    chrome.js("explainer.cards()[0].use({ across: 9, up: 9 })")
    chrome.js(f"{CLICK}('.undo')")
    assert chrome.js(IDLE) and chrome.errors == []
    assert chrome.js(VALUES) == [{"across": 2, "up": 3}] and chrome.js("document.querySelector('.undo').hidden")
    chrome.open(two(project, ("5, 6, 7", "5, undefined, 7")) + "#1", 1200, 800, still=False)
    chrome.js("explainer.cards()[0].use({ across: 9 })")
    chrome.js(f"{CLICK}('.next')")
    assert chrome.js(IDLE) and chrome.js(VALUES) == [{"across": 2, "up": 3}]
    assert len(chrome.errors) == 1 and "isn't a number" in chrome.errors[0]


@needs_browser
def test_the_switch_keeps_the_change_of_the_card_that_the_reader_changed(project, chrome):
    chrome.open(put(project, text=EXAMPLE, script="example_check.py").as_uri() + "#all", 1280, 940)
    x, y = chrome.js("""(() => {
      const k = explainer.cards()[1].handle('school').querySelector('.knob').getBoundingClientRect();
      return [k.x + k.width / 2, k.y + k.height / 2];
    })()""")
    chrome.drag((x, y), (x, y - 30))
    changed = chrome.js(VALUES)[1]
    assert changed["alike"] > 0.1 and chrome.js("explainer.step()") == 1
    chrome.js(f"{CLICK}('#by-step')")
    assert chrome.js("location.hash") == "#2" and chrome.js(VALUES) == [changed]


@needs_browser
def test_keys_reach_both_settings_and_come_back(project, chrome):
    chrome.open(two(project) + "#1", 1200, 800)
    chrome.js("explainer.cards()[0].handle('both').focus()")
    for key, now in (
        ("ArrowUp", (2, 4)),
        ("ArrowRight", (3, 4)),
        ("End", (10, 4)),
        ("Home", (0, 4)),
        ("ArrowLeft", (0, 4)),
    ):
        chrome.key(key)
        assert chrome.js(VALUES) == [{"across": now[0], "up": now[1]}], key
    chrome.js("""explainer.cards()[0].handle('both').dispatchEvent(
      new KeyboardEvent('keydown', { key: 'ArrowRight', altKey: true, bubbles: true }))""")
    assert chrome.js(VALUES) == [{"across": 0, "up": 4}]  # Alt and an arrow are the browser's
    chrome.open(put(project, text=EXAMPLE, script="example_check.py").as_uri() + "#2", 1200, 800)
    chrome.js("explainer.cards()[0].handle('school').focus()")
    for key in ["ArrowUp"] * 3 + ["ArrowDown"] * 3:
        chrome.key(key)
    assert chrome.js(VALUES) == [chrome.js("explainer.start")] and chrome.js("document.querySelector('.undo').hidden")


@needs_browser
def test_the_focus_goes_to_the_title_when_its_button_is_gone(project, chrome):
    chrome.open(two(project) + "#2", 1200, 800)
    chrome.js("document.querySelector('.next').focus()")
    chrome.js(f"{CLICK}('.next')")
    assert chrome.js(FOCUS) == "H2"  # the last step has no Next
    chrome.js("explainer.cards()[0].use({ across: 9 })")
    chrome.js("document.querySelector('.undo').focus()")
    chrome.js(f"{CLICK}('.undo')")
    assert chrome.js(FOCUS) == "H2"
    chrome.js("document.querySelector('.back').focus()")
    chrome.js(f"{CLICK}('.back')")
    assert chrome.js(FOCUS) == "BUTTON"


@needs_browser
def test_a_step_and_a_link_show_the_title(project, chrome):
    title = "document.querySelectorAll('h2')[{}].getBoundingClientRect().top"
    chrome.open(two(project) + "#1", 390, 844)
    chrome.js("scrollTo(0, 700)")
    chrome.js(f"{CLICK}('.next')")
    assert 0 <= chrome.js(title.format(0)) < 200
    long = "name, title: `Step ${name}`"
    address = two(project, (long, "name: `a step with a long name, ${name}`, title: `Step ${name}`"))
    chrome.open(address + "#all", 900, 700)
    chrome.js("document.querySelectorAll('nav button')[1].click()")
    head = chrome.js("document.querySelector('.top').getBoundingClientRect().bottom")
    assert head > 80 and head <= chrome.js(title.format(1)) < head + 60


@needs_browser
def test_one_finger_and_one_button_drag(project, chrome):
    chrome.open(two(project) + "#1", 390, 844)
    x, y = chrome.js(f"{explainer.KNOB}('both')")
    first, second = {"x": x, "y": y, "id": 1}, {"x": x + 4, "y": y + 4, "id": 2}
    chrome.ask("Input.dispatchTouchEvent", type="touchStart", touchPoints=[first])
    chrome.ask("Input.dispatchTouchEvent", type="touchStart", touchPoints=[first, second])
    chrome.ask("Input.dispatchTouchEvent", type="touchMove", touchPoints=[first, {**second, "x": x + 100}])
    assert chrome.js(VALUES) == [{"across": 2, "up": 3}]
    chrome.ask("Input.dispatchTouchEvent", type="touchMove", touchPoints=[{**first, "x": x + 40}, second])
    chrome.ask("Input.dispatchTouchEvent", type="touchEnd", touchPoints=[])
    assert chrome.js(VALUES) == [{"across": 4, "up": 3}]
    chrome.open(two(project) + "#1", 1200, 800)
    x, y = chrome.js(f"{explainer.KNOB}('both')")
    mouse = {"button": "right", "buttons": 2, "clickCount": 1}
    for kind, at in (("mousePressed", x), ("mouseMoved", x + 60), ("mouseReleased", x + 60)):
        chrome.ask("Input.dispatchMouseEvent", type=kind, x=at, y=y, **mouse)
    assert chrome.js(VALUES) == [{"across": 2, "up": 3}]


@needs_browser
@pytest.mark.parametrize(
    "old, new, said",
    [
        ("controls: {},\n      layout(w", "layout(w", "PAGE: step 1 (The main point) has no controls ({ ... })"),
        ("  show: {\n", "  shown: {\n", "PAGE: it has no show ({ ... })"),
        (
            'sets: ["side"]',
            'sets: ["sied"]',
            "PAGE: step 2 (Try it): control corner names the setting sied, and there is none",
        ),
        (
            "views: { chart: { x: 0",
            "views: { chrt: { x: 0",
            "PAGE: step 1 (The main point): layout names the view chrt",
        ),
        (
            "          square: { x: 0, y: 0, w: half",
            "          chart2: { x: 0, y: 0, w: half",
            "layout names the view chart2",
        ),
        ('view: "square"', 'view: "squares"', "PAGE: control corner names the view squares, and there is none"),
        ('drag: "xy"', 'drag: "both"', "PAGE: step 2 (Try it): control corner has drag both; it is x, y or xy"),
        ("start: 3, from: 1", 'start: "3", from: 1', "PAGE: setting side has no start (number)"),
        ("step: 0.5", 'step: "0.5"', "PAGE: setting side has no step (number)"),
        (', label: "The square\'s corner"', "", "PAGE: control corner has no label (string)"),
        ('  note: "An example with made-up numbers.",\n', "", "PAGE: it has no note (string)"),
        ("s.say.area, beside", "s.say.areaa, beside", "say has no areaa"),
        (
            "+ kit.text(x(side) - 12, y(area) - 12, s.say.area, beside)",
            '+ kit.text(x(side) - 12, y(area) - 12, s.say.area, { color: "area" })',
            "text is ink or soft, not area",
        ),
        ('colors: { area: "blue" }', 'colors: { area: "red" }', "no color for area"),
    ],
)
def test_a_slip_in_the_page_s_part_has_a_clear_message(project, chrome, old, new, said):
    chrome.open(put(project, (old, new)).as_uri() + "#1", 1200, 800)
    assert len(chrome.errors) == 1 and said in chrome.errors[0], chrome.errors


@needs_browser
def test_a_start_with_many_digits_is_the_start_after_the_switch(project, chrome):
    chrome.open(put(project, ("start: 3, from: 1", "start: 10 / 3, from: 1")).as_uri() + "#2", 1200, 800)
    chrome.js(f"{CLICK}('#on-one-page')")
    assert chrome.js("[...document.querySelectorAll('.undo')].every(e => e.hidden)")
    assert chrome.js(VALUES) == [chrome.js("explainer.start")] * 2


@needs_browser
def test_the_example_s_two_parts_add_up(project, chrome):
    """The three numbers as the page writes them, at every number of pupils per school."""
    chrome.open(put(project, text=EXAMPLE, script="example_check.py").as_uri() + "#3", 1200, 800)
    for pupils in range(5, 61):
        chrome.js(f"explainer.cards()[0].use({{ pupils: {pupils} }})")
        said = chrome.js("explainer.cards()[0].say()")
        schools, own, error = (float(said[k]) for k in ("fromSchools", "fromPupils", "error"))
        assert schools + own == pytest.approx(error, abs=1e-9), pupils


@needs_browser
def test_a_written_number_may_be_a_number(project, chrome):
    changed = put(project, ('side: v => v.toFixed(1) + " cm",', "side: v => Math.round(v * 10) / 10,"))
    assert tour(chrome, changed) == []


def test_the_colors_stand_out_from_the_card_in_light_and_dark():
    def light(color):
        parts = [int(color[i : i + 2], 16) / 255 for i in (1, 3, 5)]
        parts = [p / 12.92 if p <= 0.03928 else ((p + 0.055) / 1.055) ** 2.4 for p in parts]
        return 0.2126 * parts[0] + 0.7152 * parts[1] + 0.0722 * parts[2]

    looks = [
        dict(re.findall(r"--([a-z]+): (#[0-9a-f]{6});", part))
        for part in re.findall(r"\{([^{}]*--page:[^{}]*)\}", PAGE)
    ]
    assert len(looks) == 3 and looks[1] == looks[2]
    for look in looks:
        for name, least in (("blue", 3), ("orange", 3), ("green", 3), ("gray", 3), ("soft", 4.5), ("ink", 4.5)):
            pair = sorted((light(look[name]), light(look["surface"])))
            assert (pair[1] + 0.05) / (pair[0] + 0.05) >= least, (name, look[name])


# -- the file --------------------------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "extra, said",
    [
        ('<img src="https://example.org/a.png">', "a tag that loads a file"),
        ('<link rel="stylesheet" href="look.css">', "a tag that loads a file"),
        ("<style>@import 'look.css';</style>", "@import"),
        ("<style>p { background: url(paper.png); }</style>", "url() of a file"),
        ("<script>fetch('data.json')</script>", "a request from the script"),
        ("<script type=module>\nimport './more.js';\n</script>", "a request from the script"),
        ("<script type=module>\nimport { a,\n b } from './more.js';\n</script>", "a request from the script"),
    ],
)
def test_a_file_from_outside(extra, said):
    findings, _ = explainer.check_file(explainer.stamped(PAGE.replace("</body>", extra + "</body>")))
    assert len(findings) == 1 and said in findings[0]


def test_what_a_page_may_have():
    fine = (
        '<a href="https://example.org">source</a><img src="data:image/png;base64,AA=="><svg><use href="#mark"/></svg>'
        "<p>\nimport duties from the last year\n</p>"
    )
    assert explainer.check_file(explainer.stamped(PAGE.replace("</body>", fine + "</body>"))) == ([], [])


def test_the_kit_s_part_edited_or_older():
    edited = explainer.stamped(PAGE).replace("max-width: 1120px", "max-width: 1400px")
    assert "was edited" in explainer.check_file(edited)[0][0]
    older = explainer.stamped(PAGE.replace("max-width: 1120px", "max-width: 1400px"))
    findings, notes = explainer.check_file(older)
    assert findings == [] and "another version of the kit (kit " in notes[0]
    assert "has no version" in explainer.check_file(PAGE)[0][0]
    with pytest.raises(KitError, match="the kit's part twice"):
        explainer.check_file(PAGE.replace("/* kit part: end */", "", 1))


# -- what the page says about itself ---------------------------------------------------------------------------------


@needs_browser
@pytest.mark.parametrize(
    "old, new, said",
    [
        (
            'Doubling the side makes the area four times as large.",\n    reader',
            '",\n    reader',
            "about.takeaway is empty",
        ),
        ('step: 0.5, source: "made up"', "step: 0.5", "setting side has no source"),
        ("start: 3, from: 1", "start: 9, from: 1", "setting side starts outside its range"),
        (
            'changes: ["square", "chart"], same: {}',
            'changes: ["square"], same: {}',
            "chart is in neither changes nor same",
        ),
        (
            'changes: ["square", "chart"], same: {}',
            'changes: ["square"], same: { chart: "it is fixed" }',
            "doesn't say why chart stays the same",
        ),
        (
            'controls: { corner: { sets: ["side"], drag: "xy", changes: ["square", "chart"], same: {} } }',
            "controls: {}",
            "the last step has no control for side",
        ),
        ('changes: ["square", "chart"], same: {}', 'changes: ["square", "chart"]', "needs changes, a list of views"),
        ('drag: "xy", changes: ["square", "chart"],', 'drag: "xy",', "needs changes, a list of views"),
    ],
)
def test_what_the_page_leaves_out(project, chrome, old, new, said):
    findings = explainer.check_plan(describe(chrome, put(project, (old, new))))
    assert len(findings) == 1 and said in findings[0]


@needs_browser
@pytest.mark.parametrize(
    "source, macros, said",
    [
        ('{ macro: "\\\\SquareSide" }', r"\newcommand{\SquareSide}{3.0}% src=a.R", None),
        (
            '{ macro: "SquareSide" }',
            r"\newcommand{\SquareSide}{3.2}% src=a.R",
            "starts at side = 3, and \\SquareSide now prints 3.2",
        ),
        ('{ macro: "SquareArea", is: "area" }', r"\newcommand{\SquareArea}{9}% src=a.R", None),
        ('{ macro: "SquareShare", times: 0.01 }', r"\newcommand{\SquareShare}{300\%}% src=a.R", None),
        ('{ macro: "SquareSide" }', r"\newcommand{\Other}{3}% src=a.R", "has no macro \\SquareSide"),
        ('{ macro: "SquareSide", times: "1" }', r"\newcommand{\SquareSide}{3}% src=a.R", "times in its source is '1'"),
        ('{ macro: "SquareSide", is: "edge" }', r"\newcommand{\SquareSide}{3}% src=a.R", "its source names edge"),
        ('{ macro: "SquareSide" }', r"\newcommand{\SquareSide}{3 to 4}% src=a.R", "not one number"),
    ],
)
def test_a_start_from_the_paper(project, chrome, source, macros, said):
    (project / "paper/generated").mkdir(parents=True)
    (project / "paper/generated/numbers.tex").write_text(macros + "\n")
    page = describe(chrome, put(project, ('source: "made up"', f"source: {source}")))
    findings = explainer.check_macros(project, page, {"side": 3, "area": 9, "double": 36})
    assert findings == [] if said is None else len(findings) == 1 and said in findings[0]


@pytest.mark.parametrize(
    "tex, number",
    [
        ("1{,}234", 1234),
        (r"\ensuremath{-}1.25", -1.25),
        (r"70\%", 70),
        ("0.050", 0.05),
        ("a few", None),
        ("3,000", 3000),
        (r"1\,234", 1234),
        (".5", 0.5),
        ("1.5e-5", 1.5e-5),
        ("3,00", None),
    ],
)
def test_a_printed_number(tex, number):
    assert (explainer.printed(tex) or (None,))[0] == number


def test_half_the_last_digit_of_a_printed_number():
    halves = [explainer.printed(tex)[1] for tex in ("3", "0.050", "1.5e-5", "1{,}234.5")]
    assert halves == pytest.approx([0.5, 0.0005, 0.05e-5, 0.05])


def test_more_settings_than_a_page_should_have():
    one = {"name": "a", "start": 1, "from": 0, "to": 2, "source": "made up"}
    page = {"about": dict.fromkeys(("question", "takeaway", "reader"), "x"), "note": "x", "controls": {}, "results": []}
    step = {"name": "a", "controls": {}, "views": [], "words": ""}
    for n in (6, 7):
        found = explainer.check_plan({**page, "settings": {f"s{i}": one for i in range(n)}, "steps": [step]})
        assert any("with at most 6" in f for f in found) == (n == 7)


# -- the formulas ----------------------------------------------------------------------------------------------------


@needs_browser
@pytest.mark.parametrize(
    "old, new, said",
    [
        (
            "area: side * side,",
            "area: side * side * (side > 7 ? 1.001 : 1),",
            "result area differs from p_check.py at 1 of 5 points: at side = 8",
        ),
        ("area: side * side,", "area: side * side, edge: 4 * side,", "p_check.py has no column for the result edge"),
        (
            "double: (2 * side) ** 2",
            "double: (2 * side) ** 2 / (side < 8 ? 1 : 0)",
            "result double isn't a finite number at side = 8: Infinity",
        ),
        (
            "return { area: side * side,",
            "if (side === 6.25) throw new Error('no such'); return { area: side * side,",
            "results fails at 1 of 5 points: at side = 6.25, Error: no such",
        ),
        (
            "return { area: side * side,",
            "if (side > 7) return { area: 64 }; return { area: side * side,",
            "result double isn't a finite number at side = 8: undefined",
        ),
    ],
)
def test_a_wrong_formula(project, chrome, old, new, said):
    path = put(project, (old, new))
    findings = explainer.check_formulas(project, path.with_name("p_check.py"), describe(chrome, path), chrome)
    assert len(findings) == 1 and said in findings[0]


@needs_browser
@pytest.mark.parametrize("wrong", ["inf", "Inf", "nan", "", "9 cm"])
def test_a_check_script_that_writes_no_finite_number(project, chrome, wrong):
    path = put(project)
    script = path.with_name("p_check.py")
    body = script.read_text(encoding="utf-8") + (
        "\nrows = open(sys.argv[2], encoding='utf-8').read().splitlines()\nlast = rows[-1].split(',')\n"
        f"last[rows[0].split(',').index('area')] = {wrong!r}\n"
        "open(sys.argv[2], 'w', encoding='utf-8').write('\\n'.join([*rows[:-1], ','.join(last)]) + '\\n')\n"
    )
    script.write_text(body, encoding="utf-8")
    findings = explainer.check_formulas(project, script, describe(chrome, path), chrome)
    assert len(findings) == 1 and "result area differs from p_check.py at 1 of 5 points: at side = 8" in findings[0]


def test_a_python_project_runs_the_script_with_its_own_python(project, monkeypatch):
    script, runs = put(project).with_name("p_check.py"), []
    monkeypatch.setattr(explainer.shutil, "which", lambda name: name)
    monkeypatch.setattr(explainer, "finished", lambda run, *_: runs.append(run) or (1, "stopped here"))
    config = project / ".claude" / "research.yml"
    for languages in ("[r]", "[python]", "[r, python]"):
        config.write_text(CONFIG.replace("[r]", languages))
        with pytest.raises(KitError, match="stopped here"):
            explainer.computed(project, script, [{"side": 1}])
    assert runs[0][0] == sys.executable
    assert [r[:4] for r in runs[1:]] == [["uv", "run", "--locked", "python"]] * 2


def test_the_points_of_the_comparison():
    one = {"from": 0, "to": 9, "start": 2}
    assert [p["a"] for p in explainer.points({"a": one})] == [0, 2, 3, 6.75, 9]
    assert [p["a"] for p in explainer.points({"a": {**one, "whole": True}})] == [0, 2, 3, 7, 9]
    assert (
        len(explainer.points({k: one for k in "abcd"})) == 5**4
        and len(explainer.points({k: one for k in "abcdef"})) == 3**6
    )


def test_a_check_script_that_fails_or_writes_nothing(project):
    script = put(project).with_name("p_check.py")
    for body, said in (
        ("raise SystemExit('no data')", "no data"),
        ("", "wrote no results"),
        ("import sys; open(sys.argv[2], 'w').write('area\\n1\\n')", "1 rows for 2 points"),
        ("import sys; open(sys.argv[2], 'wb').write(b'area\\n\\xff\\n')", "isn't UTF-8"),
    ):
        script.write_text(body)
        with pytest.raises(KitError, match=said):
            explainer.computed(project, script, [{"side": 1}, {"side": 2}])


def test_a_check_script_that_does_not_end(project, tmp_path, monkeypatch):
    monkeypatch.setattr(explainer, "LIMIT", 2)
    script, child = put(project).with_name("p_check.py"), tmp_path / "child"
    script.write_text(
        "import subprocess, time\n"
        f"open({str(child)!r}, 'w').write(str(subprocess.Popen(['sleep', '60']).pid))\ntime.sleep(60)\n"
    )
    with pytest.raises(KitError, match="p_check.py didn't finish within 2 seconds"):
        explainer.computed(project, script, [{"side": 1}])
    assert ended(int(child.read_text()))


# -- the page in a browser -------------------------------------------------------------------------------------------

LABEL = "kit.text(q.x, q.y + 14, `${s.say.side} on"  # the square's own label, to put another text before it


@needs_browser
@pytest.mark.parametrize(
    "old, new, said",
    [
        (
            "draw(q, s) {\n        const x = side =>",
            "draw(q, s) {\n        s = s.was; const x = side =>",
            "chart should change and doesn't|9.0 is no setting or result",
        ),
        (
            "side: ((x - q.x) + (y - q.y - 30)) / 2 /",
            "side: ((x - q.x) + (y - q.y - 30)) / 2.2 /",
            "its `set` and `at` don't match",
        ),
        (LABEL, f"kit.text(q.x, q.y + 14, 'overlapping') + {LABEL}", 'the texts "overlapping" and'),
        (
            LABEL,
            f"kit.text(q.x + 118, q.y + 146, 'a label') + {LABEL}",
            'the handle "The square\'s corner" covers the text "a label"',
        ),
        (LABEL, f"kit.text(q.x - 40, q.y + 400, 'a label') + {LABEL}", 'the text "a label" is partly outside'),
        (
            LABEL,
            f"kit.text(q.x + 10, q.y + 35, 'up') + {LABEL}",
            'the text "up" runs across the edge of a bar',
        ),
        (LABEL, f"kit.text(q.x + 200, q.y + 400, `about ${{0 / 0}}`) + {LABEL}", 'the picture says "about NaN"'),
        ('title: "Change the side"', 'title: "Change the side of the 2 pictures"', "the title has 2 in it"),
        ("const u = this.unit(q), side", "const u = this.unti(q), side", "step 2 (Try it): the page's script failed"),
        (
            '= <b data-v="area"></b></p>\n        <p class="small">',
            '= <b data-v="aera"></b></p>\n        <p class="small">',
            "step 2 (Try it): the page's script failed: Error: say has no aera",
        ),
        (
            "const u = this.unit(q), side",
            "if (s.values.side > 7) throw new Error('too large'); const u = this.unit(q), side",
            "step 2 (Try it), control corner, side = 8: the page's script failed: Error: too large|on the way back",
        ),
        (
            "set: (x, y, q) => ({",
            "set: (x, y, q) => x > 200 ? missing : ({",
            "corner dragged to side = 8: the page's script failed: ReferenceError|away (its `set`",
        ),
        (
            "const u = this.unit(q), side",
            "if (window.explainer && explainer.busy()) throw new Error('moving'); const u = this.unit(q), side",
            "step 2 (Try it), on the way back to the start: the page's script failed: Error: moving",
        ),
        (
            "hover(x, y, q, s) {",
            "hover(x, y, q, s) { if (x > q.x + q.w / 2) throw new Error('no place');",
            "the page's script failed: Error: no place",
        ),
        (
            LABEL,
            f"(s.values.side > 4 && s.values.side < 5 ? kit.text(q.x, q.y + 14, 'halfway') : '') + {LABEL}",
            'the texts "halfway" and',
        ),
        ("${s.show.side(side)}: ", "${s.show.side(side / 0)}: ", "with the mouse over it, the picture says"),
        (
            "hover(x, y, q, s) {",
            "late: Object.assign(new Image(), { ['sr' + 'c']: 'photo.png' }), hover(x, y, q, s) {",
            "/photo.png; it has to work on its own",
        ),
        (
            LABEL,
            f"kit.text(q.x + 90, q.y + 80, 'a long label') + {LABEL}",
            'the text "a long label" runs across the edge of a bar',
        ),
        ("each side, ${s.say.area}`", "each side, ${s.values.side ** 2 + 1} cm²`", "is no setting or result"),
        ("<i>s</i> is the side.", "<i>s</i> is the side, now 3.", "the text has 3 typed in it"),
        (
            "<i>s</i> is the side.</p>",
            '<i>s</i> is the side.</p><div style="width: 2000px">wide</div>',
            "the page is wider than the window",
        ),
        (
            "hover(x, y, q, s) {",
            "late: setTimeout(() => { throw new Error('too late'); }), hover(x, y, q, s) {",
            "the page's script failed: Error: too late",
        ),
        (
            "hover(x, y, q, s) {",
            "late: new Image().src = ['https:', '', 'example.invalid', 'a.png'].join('/'), hover(x, y, q, s) {",
            "the page asked for https://example.invalid/a.png",
        ),
    ],
)
def test_a_fault_on_the_page(project, chrome, old, new, said):
    path = put(project, (old, new))
    chrome.open(path.as_uri() + "#1", 1200, 800)
    findings = explainer.Tour(chrome, path.as_uri(), chrome.js(explainer.DESCRIBE), (1200,)).run()
    for one in said.split("|"):
        assert any(one in f for f in findings), findings
    assert all(any(one in f for one in said.split("|")) for f in findings), findings


@needs_browser
def test_a_view_that_should_stay_the_same(project, chrome):
    change = (
        'changes: ["square", "chart"], same: {}',
        'changes: ["square"], same: { chart: "the side", area: "the side" }',
    )
    findings = tour(chrome, put(project, change))
    assert [re.search(r"corner: (.*) should", f).group(1) for f in findings] == ["chart", "the result area"]


@needs_browser
def test_a_setting_that_its_control_does_not_change(project, chrome):
    """Two ways: the handle goes to the place by changing another setting, or it has no place for the setting."""
    more = (
        (
            'source: "made up" },\n  },',
            'source: "made up" },\n    depth: { name: "depth", start: 3, from: 1, to: 8, source: "made up" },\n  },',
        ),
        ('sets: ["side"]', 'sets: ["side", "depth"]'),
        ("results({ side }) {", "results({ side: own, depth }) {\n    const side = own + depth - 3;"),
    )
    place = ("const side = s.values.side * PAGE", "const side = (s.values.side + s.values.depth - 3) * PAGE")
    for changes in (more, (*more, place)):
        findings = tour(chrome, put(project, *changes))
        assert any("it doesn't set depth" in f for f in findings), findings


@needs_browser
def test_a_start_closer_to_the_end_than_an_arrow_key_goes(project, chrome):
    assert not [f for f in tour(chrome, put(project, ("start: 3, from: 1", "start: 7.9, from: 1"))) if "arrow" in f]
    stuck = ("change(id, { [k]: asked });", "change(id, { [k]: values[k] });")
    assert [f for f in tour(chrome, put(project, stuck)) if "an arrow key doesn't change side and back" in f]


@needs_browser
def test_a_handle_over_the_label_of_an_axis(project, chrome):
    """At the start it's a finding; once the reader has moved the handle, it isn't."""
    tick = "kit.tick(q.x + {0} * this.unit(q), q.y + 34 + {0} * this.unit(q), 'mark', {{ anchor: 'middle' }}) + "
    for side, said in ((3, True), (4.5, False)):
        findings = tour(chrome, put(project, (LABEL, tick.format(side) + LABEL)))
        assert any('covers the text "mark"' in f for f in findings) == said, findings


@needs_browser
@pytest.mark.parametrize(
    "old, new, said",
    [
        ("<i>s</i> is the side.</p>", '<i>s</i> is the side.</p><div style="width: 700px">wide</div>', "is wider than"),
        (
            "square: { x: 0, y: 0, w: half, h: narrow ? 300 : 420 }",
            "square: { x: 0, y: narrow ? 900 : 0, w: half, h: narrow ? 300 : 420 }",
            "has to scroll to see its first handle",
        ),
        ("side: ((x - q.x) + (y - q.y - 30)) / 2 /", "side: ((x - q.x) + (y - q.y - 30)) / 2.2 /", "don't match"),
    ],
)
def test_a_fault_on_a_phone(project, chrome, old, new, said):
    findings = tour(chrome, put(project, (old, new)), width=390)
    assert any(said in f for f in findings), findings


@needs_browser
def test_words_that_are_no_fault(project, chrome):
    """A label with "null" in it, a comma after a number, and a drawing that writes its values out as JSON."""
    label = "`${s.say.side} on each side, ${s.say.area}`"
    fine = "`side ${Math.round(s.values.side)}, under the null, ${JSON.stringify(s.values).length && s.say.area}`"
    whole = (
        ("side: { name", "side: { whole: true, name"),
        ('v.toFixed(1) + " cm",', "v.toFixed(0),"),
        ("step: 0.5", "step: 1"),
    )
    assert tour(chrome, put(project, (label, fine), *whole)) == []


def test_the_numbers_in_a_text():
    said = "n = 100, power 1,234.5, or 12,34 and 1,2345 of 0.05."
    assert explainer.NUMBER.findall(said) == ["100", "1,234.5", "12", "34", "1", "2345", "0.05"]


@needs_browser
def test_arrow_keys_with_a_second_setting_at_its_end(project, chrome):
    two(project, ("start: 3, from: 0", "start: 10, from: 0"), ('drag: "x"', 'drag: "y"'))
    path = project / explainer.FOLDER / "p.html"
    assert not [f for f in tour(chrome, path) if "arrow" in f]


@needs_browser
def test_a_number_marked_as_fixed(project, chrome):
    assert (
        tour(chrome, put(project, ("<i>s</i> is the side.", '<i>s</i> is one of <span class="fixed">4</span> sides.')))
        == []
    )


@needs_browser
def test_a_touch_that_scrolls_the_page(project, chrome):
    lines = [line for line in PAGE.splitlines(True) if 'addEventListener("touchstart"' in line]
    path = put(project, (lines[0], ""), ('drag: "xy"', 'drag: "y"'))
    assert any("dragging it scrolls the page" in f for f in tour(chrome, path, width=390)), tour(
        chrome, path, width=390
    )
    assert tour(chrome, put(project), width=390) == []


# -- the command -----------------------------------------------------------------------------------------------------


def run(project, out, *more):
    return explainer.main(["check", "p", "--project", str(project), "--out", str(out), *more])


@pytest.mark.parametrize("which", ["none", "no program", "ends at once"])
def test_without_a_browser(project, tmp_path, monkeypatch, capsys, which):
    """The file's own findings and the publishing line are printed all the same."""
    put(project, ("</body>", '<img src="a.png"></body>'))
    (project / ".claude" / "research.yml").write_text(CONFIG + "publish_pages: false\n")
    broken = tmp_path / "chrome"
    broken.write_text("#!/bin/sh\necho 'No usable sandbox!' >&2\nexit 1\n")
    broken.chmod(0o755)
    if which == "none":
        monkeypatch.setattr(browser, "find", lambda: None)
    else:
        monkeypatch.setenv("KIT_CHROME", str(broken if which == "ends at once" else tmp_path / "missing"))
    assert run(project, tmp_path / "out") == 2
    said = capsys.readouterr()
    assert "a tag that loads a file" in said.out and "publishing: turned off" in said.out
    assert "not fully checked" in said.err
    assert {"none": "were not checked", "no program": "names no program", "ends at once": "No usable sandbox!"}[
        which
    ] in said.err


@needs_browser
@pytest.mark.parametrize(
    "change, said",
    [
        (("area: side * side,", "area: side * side + 1,"), "result area differs from p_check.py"),
        (("<i>s</i> is the side.", "<i>s</i> is the side, now 3."), "the text has 3 typed in it"),
        (('source: "made up"', 'source: { macro: "Side" }'), "\\Side now prints 4"),
    ],
)
def test_the_command_runs_each_group_of_checks(project, tmp_path, capsys, change, said):
    (project / "paper/generated").mkdir(parents=True)
    (project / "paper/generated/numbers.tex").write_text("\\newcommand{\\Side}{4}% src=a.R\n")
    put(project, change)
    assert run(project, tmp_path / "out") == 1
    assert said in capsys.readouterr().out and list((tmp_path / "out").iterdir()) == []


@needs_browser
def test_a_failing_check_script_leaves_the_other_findings(project, tmp_path, capsys):
    put(project, ("</body>", '<img src="a.png"></body>')).with_name("p_check.py").write_text(
        "raise SystemExit('no data')"
    )
    assert run(project, tmp_path / "out") == 2
    said = capsys.readouterr()
    assert "a tag that loads a file" in said.out and "publishing: only" in said.out and "no data" in said.err


@needs_browser
def test_a_mistake_in_the_check_is_not_a_finding(project, tmp_path, monkeypatch, capsys):
    """What was found before it is printed all the same."""
    put(project, ("</body>", '<img src="a.png"></body>'))
    monkeypatch.setattr(explainer, "check_plan", lambda page: page["missing"])
    assert run(project, tmp_path / "out") == 2
    said = capsys.readouterr()
    assert "KeyError: 'missing'" in said.err and "a tag that loads a file" in said.out and "publishing:" in said.out


def test_images_that_cannot_be_written(project, tmp_path, capsys):
    put(project)
    out = tmp_path / "out"
    out.mkdir(mode=0o500)
    if os.access(out, os.W_OK):
        pytest.skip("this user may write everywhere")
    assert run(project, out) == 2 and "no permission to write there" in capsys.readouterr().err


@needs_browser
def test_old_images_go_and_other_files_stay(project, tmp_path):
    put(project)
    out = tmp_path / "out"
    out.mkdir()
    for name in ("p-ends-3.png", "p-old-page.png", "p-notes.png"):
        (out / name).write_text("x")
    assert run(project, out) == 0
    kept = ["p-dark.png", "p-ends.png", "p-notes.png", "p-old-page.png", "p-page.png", "p-phone.png"]
    assert sorted(p.name for p in out.iterdir()) == kept


@needs_browser
@pytest.mark.parametrize("times", [1, 4])
def test_stopped_from_outside(project, tmp_path, times):
    """SIGTERM, as a caller's time limit sends it, also again while the browser closes: nothing stays."""
    child = tmp_path / "child"
    temporary = Path(tempfile.mkdtemp(prefix="kit-"))  # a short path: the browser makes a socket below it
    put(project).with_name("p_check.py").write_text(
        f"import os, time\nopen({str(child)!r}, 'w').write(str(os.getpid()))\ntime.sleep(60)\n"
    )
    script = KIT / "plugins/kit/scripts/explainer.py"
    command = [sys.executable, "-B", script, "check", "p", "--project", project, "--out", tmp_path / "out"]
    with subprocess.Popen(command, env={**os.environ, "TMPDIR": str(temporary)}, stderr=subprocess.PIPE) as process:
        for _ in range(400):
            if child.is_file() and child.read_text():
                break
            time.sleep(0.05)
        assert list(temporary.iterdir())
        for _ in range(times):
            process.send_signal(signal.SIGTERM)
            time.sleep(0.03)
        assert process.wait(20) == 143, process.stderr.read().decode()
    temporary.rmdir()  # empty
    assert ended(int(child.read_text()))


@needs_browser
def test_a_script_that_doesn_t_start_and_publishing_turned_off(project, tmp_path, capsys):
    put(project, ('note: "An example', 'note: missing, was: "An example'))
    config = project / ".claude" / "research.yml"
    config.write_text(CONFIG + "publish_pages: false\n")
    assert explainer.main(["check", "p", "--project", str(project), "--out", str(tmp_path / "out")]) == 1
    said = capsys.readouterr().out
    assert (
        "the page's script failed: ReferenceError: missing is not defined" in said and "publishing: turned off" in said
    )
    config.write_text(CONFIG + "publish_pages: sometimes\n")
    assert explainer.main(["check", "p", "--project", str(project), "--out", str(tmp_path / "out")]) == 2


def test_names_and_folders(project, capsys):
    put(project)
    for arguments, said in (
        (["new", "My page"], "lower-case letters"),
        (["check", "none", "--out", "/var/tmp/x"], "doesn't exist"),
        (["check", "p", "--out", str(project / "images")], "is inside the project"),
        (["check", "p", "--out", __file__], "File exists"),
    ):
        assert explainer.main([*arguments, "--project", str(project)]) == 2
        assert said in capsys.readouterr().err


def test_files_that_are_not_text_or_are_there_twice(project, tmp_path, capsys):
    page = put(project)
    page.write_bytes(page.read_bytes() + b"\xff")
    assert run(project, tmp_path / "out") == 2 and "isn't UTF-8" in capsys.readouterr().err
    page.with_name("p_check.R").write_text("")
    assert run(project, tmp_path / "out") == 2 and "two check scripts for p" in capsys.readouterr().err


@needs_browser
def test_a_page_for_another_version_of_the_check(project, tmp_path, capsys):
    put(project, ("    version: 1, page: PAGE", "    version: 2, page: PAGE"))
    assert run(project, tmp_path / "out") == 2 and "another version of this check (2, not 1)" in capsys.readouterr().err


def test_the_stamp_names_the_kit_s_version():
    version = json.loads((KIT / "plugins/kit/.claude-plugin/plugin.json").read_text())["version"]
    assert re.fullmatch(rf"kit {re.escape(version)}, [0-9a-f]{{16}}", explainer.parts(explainer.stamped(PAGE))[0])
