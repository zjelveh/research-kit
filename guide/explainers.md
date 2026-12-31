# Explainer pages

This page covers `/kit:explainer`, which makes interactive pages that explain an idea with formulas. Back to the [front page](../README.md).

## What a page looks like

An explainer is one HTML file that answers one question in a few steps. Each step has a picture and a few sentences. In most steps you drag a part of the picture, such as a point on a curve, and see which results change and which stay the same. The first step shows the main point, and the last one lets you change every setting.

The kit's [example](../plugins/kit/templates/explainer/example.html) asks whether a study in schools should add pupils to each school or add schools. Download it and open it in a browser.

The pages are in `notes/explainers/`. A page loads no other file, so it also works offline.

## When to use one

- **The idea has formulas,** such as how large a sample must be, or what clustering does to a standard error.
- **One fixed picture makes the point:** use [`/kit:figures`](numbers-tables-figures.md#kitfigures) instead.
- **You want to know what the paper's results would be under another analysis choice:** a page can't show that, because the analysis has to run again.

## How a page is made

1. Claude shows you a plan: the question, the main point, the settings and where their starting values come from, the ideas the reader may not know, and the steps. It writes no code until you approve the plan.
2. Claude writes the page, and a second script that computes the same results another way.
3. Claude runs the check below and looks at pictures of every step.
4. You try the page. Claude commits it, with its script, once you approve it.

## What the check covers

The check opens the page in Chrome or Chromium, so one of them must be installed.

- It compares the page's results with the second script's, over the range of every setting.
- It drags every handle, by mouse and by touch, and checks that each picture changes, or stays the same, as the page says.
- It looks for text on top of other text, numbers typed by hand, and files the page asks for.
- When a starting value is one of the paper's numbers, it checks that the paper still has that number.

The check can't tell whether the page explains the idea well. Try it yourself, and tell Claude what you didn't follow.

## Publishing

A page stays in the project unless you ask Claude to publish it. It then becomes a private page on claude.ai, which you can share from there.

To turn publishing off in a project, add `publish_pages: false` to `.claude/research.yml`. Claude then doesn't publish a page even when you ask. This is an instruction to Claude: no hook blocks the publishing itself.
