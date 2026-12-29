# Command reference

[← rmsend](../README.md)

| Command | What it does |
|---|---|
| `rmsend URL\|FILE ...` | send articles, notes, PDFs or EPUBs ([options](sending.md#all-options-for-rmsend-urlfile)) |
| `rmsend paper [EDITION ...]` | make and send a daily paper ([options](paper.md#options-for-rmsend-paper-queue-and-schedule)) |
| `rmsend journal [MONTH]` | make and send a month of journal pages ([settings](journal.md#journal-rmsend-journal)) |
| `rmsend forms [FORM ...]` | make your note templates into forms and send them ([settings](forms.md#forms-rmsend-forms)) |
| `rmsend edit FILE.md\|FILE.docx`, `--apply` | send a draft to mark up; bring the marks back as changes to review, or as tracked changes in a copy of a Word file ([how](red-pen.md#red-pen-editing-rmsend-edit)) |
| `rmsend queue URL ...` | save articles for the next paper |
| `rmsend schedule install\|status\|remove` | make papers on a schedule |
| `rmsend pull [NAME ...]` | bring highlights, margin notes and notebooks into the vault ([options](pull.md#bringing-notes-back-rmsend-pull)) |
| `rmsend setup` | pair with the reMarkable cloud (once) |
| `rmsend doctor` | check tools, pairing, USB and the local model |

Every command takes `-h` for its help.
