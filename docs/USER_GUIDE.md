# User guide

## Talking to it

Write normally. It handles tasks, commitments, assessments, moves, cancellations, completions, difficulties, things to remember, and questions about your schedule, deadlines, learning or course material.

| You say | It does |
|---|---|
| fluids report due 12 March worth 30% | records the assessment and plans work for it |
| bjj every tue and thu 7 to 9pm | adds a repeating commitment |
| move my revision to tomorrow morning because I need to finish the CFD project tonight | proposes both changes and replans |
| I missed two hours this morning | finds new time for unfinished work |
| what am I falling behind on | tested weak topics and near deadlines |
| calculate 5 kN/m * (4 m)^2 / 8 in kN m | works it out with units |
| undo | reverses the last change |

One clear addition happens immediately and can be undone. Anything that involves several changes, moves, deletes or edits is shown first; untick what you don't want. If a time or date is missing it asks. Assumptions, such as which "next Friday" you meant, are stated.

**Attach text** sends text you selected or copied along with one message. Nothing on your screen is read otherwise. Explaining attached text needs a language model.

## Hands-free

Double-click `windows\Add-Voice.cmd` once, restart, open Hands-free and press Start listening. Say “Jarvis, …”, or change the name on that page. For eight seconds after a reply you can carry on without the name. “Stop” ends a reply; “stop listening” turns the microphone off. Say its name to interrupt while it is speaking; headphones make that more reliable.

“Good morning” gives a spoken brief. It also handles timers, the weather (“my city is Nottingham” first), and “open …” for anything you list on that page.

## Showing it things

**Show** takes one picture from the camera, a photo or your screen, which you can check before sending. Aloud, “look at this” takes a camera picture immediately. This needs a model that accepts images. Use it for a page of working, a timetable, a whiteboard or an error message. Dates it finds are proposed, not added. Check its reading of handwriting, especially signs, indices and units.

## Changing it

It changes when you ask, in the same box:

- *track my water in glasses*, then *water 2*
- *remind me every Sunday at 7pm to plan meals* · *remind me to call mum at 6pm*
- *when I finish a session, remind me to stretch*
- *hide grades* · *put practice first* · *undo*

It also changes itself when your own data is clear: the time of day it prefers, block length, and how much it plans per day. It makes at most one such change a week, tells you why, and never repeats one you undo. **Adapt** lists every change and lets you switch to "ask me first" or "never". It cannot rewrite its own code or switch on a camera, collector or account.

## Focus

Start a session from Today or **Focus**. If you open a reported app or the camera sees your phone, you get one reminder, then at least three minutes of quiet. Afterwards you see uninterrupted time, pickups, and your longest stretch. After six sessions it can tell you when your phone usually comes out.

## Planning

The plan covers two weeks. It never overlaps commitments, never uses hours outside your day or your protected time, and says so when work will not fit. Click a block to see why it is there, mark it done or missed, keep it fixed, or move it. **Compare intensities** shows a lighter and a heavier version of the same work.

After five finished tasks with recorded time, your estimates are corrected by how long things really take you.

If you travel, the app offers to switch to local time. Repeating events keep the time of the place they happen in.

## Learning states

| State | Meaning |
|---|---|
| never studied / studied unmeasured | nothing has been tested, so nothing is claimed |
| insufficient evidence | too few answers to say |
| developing | mostly right, not yet proven on another day |
| misunderstood | confident but wrong, or the same error repeatedly |
| weak | below 70% |
| retrieval due | spaced review is due |
| demonstrated | reliably right on at least two different days |

The bar shows the plausible range for your accuracy; it narrows with evidence. *Explain* questions cannot be graded by the software, so you compare yourself with the source.

## Answers from your material

Without a model you get the relevant passages, cited. With one you get an explanation, and each cited sentence is compared with its passage. Sentences whose numbers or content are not in the source are listed as needing a check. That check catches unrelated citations and invented numbers; it does not prove reasoning correct.

## Reading scans

Install [Tesseract](https://github.com/UB-Mannheim/tesseract/wiki) and scanned pages are read during import. Printed text works; equations and handwriting are unreliable, so check them against the original.
