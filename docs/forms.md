# Forms: `rmsend forms`

[← rmsend](../README.md)

Your note templates (Obsidian templates such as `Idea Template.md`), made into
pages to write on. Each form goes into its own folder on the device:

```
/Forms
├── Ideas/       + New Idea
├── Research/    + New Research
├── Decisions/   + New Decision
├── Books/       + New Book
├── Projects/    + New Project
├── Meetings/    + New Meeting
└── Interviews/  + New Interview
```

To write a note, duplicate "+ New Idea" on the Move, rename the copy (for
example "Idea - Looper pedal") and write on it. The form itself stays blank,
ready for the next one.

```sh
rmsend forms              # make every form and send the ones that changed
rmsend forms idea book    # only these
rmsend forms --list       # what each form holds, page by page
```

How a template becomes a form:

| In the template | On the form |
|---|---|
| `# {{title}}` | a title line on the first page |
| front matter like `author:` | a field on the first page |
| `rating:` | five stars |
| `status: active # Options: active closed` | a box for each option |
| `type`, `tags`, `date`, `created`, values with `{{…}}` | left out: rmsend fills them in |
| a callout before the first section (`>[!summary] One sentence`) | two lines on the first page |
| `## Section` | a page of its own (the first one shares the title page) |
| `- [ ] Task` lines with names | boxes to tick, on the first page |
| an empty `- [ ]` | a page of to-do rows |
| `1.` `2.` `3.` or named items (`- Option A`) | the page split into one part each |
| `- [[ProjectName]]` | a field for the link at the top of the section |

Numbered tabs along the top link the pages. Each form's PDF carries its
template and the position of every section, so any copy can still be read
section by section after the template changes.

```toml
[forms]
templates = "~/Notes/Templates"     # your templates folder ("" = rmsend's own)
folder = "/Forms"

[forms.types]                       # name = template file, device folder, colour
Idea = { template = "Idea Template", folder = "Ideas" }
Decision = { template = "Decision Template", folder = "Decisions", colour = "#b3202a" }
```

Without `[forms]`, rmsend uses its own Idea, Research, Decision, Book,
Project, Meeting and Interview (job interviews you go to) templates. A form is sent again only when its template (or the device
or `ink`) changes; `--again` sends it anyway. A new version arrives next to the
old one ("+ New Idea (2)"), so delete the old one yourself. rmsend never
changes or deletes anything on the device.

## Forms back as notes

`rmsend pull` turns every filled-in copy into a note made from the form's
template, in `notebooks_dir` (or the form's `notes` folder):

- each part of the page is read on its own by the local model, so what you
  wrote under "Why" lands under `## Why`;
- ticked boxes come through: options set the field (`status: "closed"`), stars
  set `rating: 4`, ticked items and to-dos become `- [x]`;
- empty `- ` lines become one bullet per paragraph, `> [!quote]` gets your
  quote, numbered items and named parts (`- Option B: …`) get theirs;
- `{{title}}`, `{{date:…}}` and `{{time:…}}` are filled in (the date is when
  you duplicated the form), and `remarkable_id` is added to the front matter;
- a blank page you add after a form's page is more of that page's last section;
- pictures of the pages are at the end, folded away, to check the reading.

The note is named after the copy, without a leading "Idea - ". A copy left as
"+ New Idea" is named after the title you wrote. Pulling again updates the note
until you change it in the vault (ticking `processed`, say): from then on it is
yours and rmsend leaves it alone, wherever you move it.

```toml
[forms.types]
Book = { template = "Book Template", folder = "Books", notes = "Sources" }
```

`notes` is a folder in your vault (relative to the vault, or a full path).
