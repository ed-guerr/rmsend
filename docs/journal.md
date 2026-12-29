# Journal: `rmsend journal`

[← rmsend](../README.md)

A month of planner pages to write on with the pen, with the real dates printed:

```
rmsend journal 2027-01      # or: 1 (this year), this (default), next
```

| Pages | What's on them |
|---|---|
| Year (January only) | the year at a glance (twelve small calendars), then the year's goals with a box for each quarter |
| Month | a large calendar (tap a day to go to its week), with public holidays if you set `holidays`, and a small goals / accomplished table |
| Month review (not in January) | for the end of the month: how each goal went (done, part, not), average sleep, best habit, needs work, then wins, lessons and next month's focus |
| Habits | your habits across the top, written sideways, and the days down the side: mark an X; a last row to count the days for each habit |
| Sleep | 8 pm to 10 am across the top: shade the hours you slept; an hours column, and a box for the month's average |
| Expenses | a lined ledger (date, item, category letter, amount) with the category legend |
| Weeks | two pages a week: four to-do checkboxes and lines for what happened, each day; notes |
| Books | one book a page: a box for the cover with five stars under it; title, author, dates and a progress bar beside it; lines for your thoughts |

Every page has tabs along the top (Month, Habits, Sleep, Money, the weeks,
Books) that jump to that page. Each section has its own colour, and so does
each week: its tab, its page titles, and its weekend on the calendar
match. Expense categories are colour-coded too, with income always
green. Change any of them with `colours` (sections `month`, `habits`, `sleep`,
`money`, `books`; a list for `weeks`; `categories` by letter).

The file is a PDF, so it uploads like anything else (to `/Journal` by
default) and you write on it like a notebook. Text and lines are bold, and
the pages go through the same contrast step as everything else (`ink`,
vivid by default; `--ink` to change it for one month). Months are sized for
the Move, or the Paper Pro with `--device pro`.

Set it up under `[journal]`:

```toml
[journal]
folder = "/Journal"
habits = ["Guitar", "Gym", "8k Steps", "Vitamins", "Bed @ 10", "Phone Use"]   # up to 20
categories = { I = "Income", H = "Housing", G = "Groceries", D = "Dining", O = "Other" }
books = 6              # book pages
expense_pages = 3      # ledger pages
colours = { month = "#2f6f73", weeks = ["#d4570f", "#b3202a"], categories = { I = "#1f7a4d" } }
name = "{month_name} {year}"   # the document's name; {month} is 01–12
review = true          # the month review page
year_pages = true      # January: the year at a glance and the year's goals
schedule = "monthly 25 08:00"  # make the coming month on the 25th
holidays = ["US"]      # or ["US-CA"], ["MX"], ["US", "MX"]; [] for none (the default)
```

**Holidays.** With `holidays` set, public holidays are named in red on the
calendar (in their square) and in the day's header on the week pages, and
their dates are red on January's year page. Any country the
[holidays](https://pypi.org/project/holidays/) package knows works, with a
state or province after a dash (`US-CA`, `CA-ON`); days off moved to a
Friday or Monday show as "(obs.)".

**On a schedule.** With `schedule` set, the same job that makes papers
(`rmsend schedule install`) makes the journal: on the 25th it makes next
month's, so it's waiting on the device before the 1st. A schedule in the
first half of a month (`"monthly 1 07:00"`) makes that month instead. Each
month is made once, even if the job runs again; `rmsend schedule status`
shows when the next one is due.

| Option | Effect |
|---|---|
| `MONTH` | `2026-12`, `12` (this year), `this` (default) or `next` |
| `--no-upload` / `--usb` / `-f FOLDER` | only make the file (in `output_dir/journal/`), send over USB, or another folder |
| `-d`, `--device move\|pro` | screen to size the pages for |
| `--ink normal\|dark\|bold\|vivid` | contrast (default: the config's `ink`) |

A month that is already on the device is never replaced: a second upload
arrives as "December 2026 (2)".
