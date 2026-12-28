// rmsend journal: one month of planner pages. rmsend writes journal.json next
// to this file (see journal.py); everything that changes month to month or
// person to person comes from there.
#let cfg = json("journal.json")
#let year = cfg.year
#let month = cfg.month
#let habits = cfg.habits
#let categories = cfg.categories
#let books = cfg.books
#let ledger-pages = cfg.expense_pages
#let pg = cfg.page

// One colour per section (and per week), used for its tab, heading and trim.
#let col = cfg.colours
#let C = (month: rgb(col.month), habits: rgb(col.habits), sleep: rgb(col.sleep),
  money: rgb(col.money), books: rgb(col.books))
#let week-colour(w) = rgb(col.weeks.at(calc.rem(w - 1, col.weeks.len())))
#let soft(c) = c.lighten(80%)
#let holiday-colour = rgb("#b3202a")
// Public holidays by date ("2026-12-25": "Christmas Day"), for the countries in the config.
#let holiday(d) = cfg.holidays.at(d.display("[year]-[month]-[day]"), default: none)
#let weekend = rgb("#f3efe6")
#let faint = luma(140)     // grid lines
#let thin = 0.6pt
#let mid = 0.9pt
#let rule = luma(110)      // writing lines
#let pitch = 6mm
#let usable = (pg.height - pg.top - pg.bottom) * 1mm

#set document(title: cfg.title)
#set page(width: pg.width * 1mm, height: pg.height * 1mm,
  margin: (x: pg.x * 1mm, top: pg.top * 1mm, bottom: pg.bottom * 1mm))
#set text(font: ("Avenir Next", "Helvetica Neue", "DejaVu Sans"), size: 7pt, weight: "medium", fill: black, lang: "en")
#set par(spacing: 0pt)
// Page titles are headings, so the PDF has bookmarks; the colour is the section's.
#show heading: it => block(above: 2.5mm, below: 2mm, it.body)
#let title(body, c) = { set text(12pt, weight: "bold", fill: c); heading(body) }

// Solid writing lines every `p`, as many as fit the space.
#let ruled(p) = layout(size => {
  for i in range(1, int(size.height / p) + 1) { place(dy: i * p, line(length: 100%, stroke: thin + rule)) }
})
#let lines(h, p: pitch, ..args) = block(width: 100%, height: h, ..args, ruled(p))
#let small(body) = text(5.8pt, weight: "medium", fill: luma(55), body)
#let label-text(body, c) = text(6pt, weight: "bold", fill: c, body)
#let field(name, w: 100%) = box(width: w, {
  small(name); v(0.4mm)
  block(width: 100%, height: 5mm, stroke: (bottom: thin + rule))
})
#let checkbox(c) = box(width: 2.6mm, height: 2.6mm, stroke: mid + c, radius: 0.4mm, baseline: 20%)

#let first = datetime(year: year, month: month, day: 1)
#let ndays = {
  let n = 28
  while (first + duration(days: n)).month() == month { n += 1 }
  n
}
#let lead = first.weekday() - 1
#let weeks = calc.ceil((lead + ndays) / 7)
#let week-start(w) = first + duration(days: 7 * (w - 1) - lead)
#let day(n) = first + duration(days: n - 1)
#let dayname(d) = d.display("[weekday repr:short]").slice(0, 2)

#let tabs(cur) = {
  let items = (("Month", <month>, C.month), ("Habits", <habits>, C.habits), ("Sleep", <sleep>, C.sleep),
    ("Money", <money>, C.money)) + range(1, weeks + 1).map(i => (str(i), label("w" + str(i)), week-colour(i))) + (
    ("Books", <books>, C.books),)
  grid(columns: (1fr,) * 3 + (1.1fr,) + (5mm,) * weeks + (1fr,), gutter: 0.6mm,
    ..items.map(((name, target, c)) => link(target, box(width: 100%, inset: (y: 1.4mm), radius: 1mm,
      fill: if name == cur { c } else { soft(c) },
      align(center, text(5.5pt, weight: "bold", fill: if name == cur { white } else { c }, name))))))
}

#let star(c, size: 4.5mm) = {
  let pts = range(10).map(i => {
    let r = if calc.rem(i, 2) == 0 { size / 2 } else { size / 5 }
    let a = -90deg + i * 36deg
    (size / 2 + r * calc.cos(a), size / 2 + r * calc.sin(a))
  })
  box(width: size, height: size, polygon(stroke: mid + c, ..pts))
}

// ---------- Year (January only) ----------
// Twelve small calendars, then the year's goals with a box per quarter.
#let mini(m) = {
  let f = datetime(year: year, month: m, day: 1)
  let n = 28
  while (f + duration(days: n)).month() == m { n += 1 }
  let lead = f.weekday() - 1
  let name = text(6.5pt, weight: "bold", fill: C.month, f.display("[month repr:long]"))
  block(width: 100%, below: 0pt, {
    if m == month { link(<month>, name) } else { name }
    v(0.8mm)
    grid(columns: (1fr,) * 7, rows: (2.8mm,) + (3.6mm,) * 6, align: center + horizon,
      ..("M", "T", "W", "T", "F", "S", "S").map(d => text(4.5pt, weight: "bold", fill: luma(70), d)),
      ..range(42).map(i => {
        let d = i - lead + 1
        let wkend = calc.rem(i, 7) >= 5
        grid.cell(fill: if wkend and d >= 1 and d <= n { soft(C.month) } else { none },
          if d >= 1 and d <= n {
            let name = holiday(f + duration(days: d - 1))
            if name != none { text(4.8pt, weight: "bold", fill: holiday-colour, str(d)) } else { text(4.8pt, str(d)) }
          } else { [] })
      }))
  })
}
#if cfg.year_pages {
  tabs("")
  title([#year #metadata(none) <year>], C.month)
  grid(columns: (1fr,) * 3, column-gutter: 2.5mm, row-gutter: 3mm, ..range(1, 13).map(mini))
  pagebreak()
  tabs("")
  title([#year goals], C.month)
  table(columns: (4mm, 1fr) + (5.5mm,) * 4, rows: (4.5mm,) + (8.5mm,) * 8, stroke: thin + faint,
    inset: (x: 1mm), align: horizon,
    fill: (x, y) => if y == 0 { soft(C.month) },
    [], label-text([Goal], C.month), ..("Q1", "Q2", "Q3", "Q4").map(q => align(center, label-text(q, C.month))),
    ..range(1, 9).map(i => (align(center, text(6pt, weight: "bold", fill: C.month, str(i))), [], [], [], [], [])).flatten())
  v(3mm)
  label-text([Notes], C.month)
  lines(1fr)
  pagebreak()
}

// ---------- Month ----------
#tabs("Month")
#title([#first.display("[month repr:long] [year]") #metadata(none) <month>], C.month)
// Saturday and Sunday are shaded in their week's colour, matching its tab;
// tap any day for its week.
#grid(columns: (1fr,) * 7, rows: (4mm,) + (usable * 0.61 / weeks,) * weeks, stroke: thin + faint,
  ..("Mo", "Tu", "We", "Th", "Fr", "Sa", "Su").map(d =>
    grid.cell(fill: soft(C.month), align(center + horizon, label-text(d, C.month)))),
  ..range(weeks * 7).map(i => {
    let w = calc.floor(i / 7) + 1
    let d = first + duration(days: i - lead)
    grid.cell(fill: if calc.rem(i, 7) >= 5 { soft(week-colour(w)) } else { none },
      link(label("w" + str(w)), box(width: 100%, height: 100%, inset: 1mm, {
        let name = holiday(d)
        let ink = if d.month() != month { luma(140) } else if name != none { holiday-colour } else { black }
        text(6pt, weight: "bold", fill: ink, str(d.day()))
        if name != none and d.month() == month {
          v(0.6mm)
          par(leading: 0.25em, text(4.3pt, weight: "bold", fill: holiday-colour, hyphenate: false, name))
        }
      })))
  }))
#v(4mm)
#table(columns: (4mm, 1fr, 1fr), rows: (4mm,) + (5.5mm,) * 5, stroke: thin + faint,
  inset: (x: 1mm), align: horizon,
  fill: (x, y) => if y == 0 { soft(C.month) },
  [], label-text([Goals], C.month), label-text([Accomplished], C.month),
  ..range(1, 6).map(i => (align(center, text(6pt, weight: "bold", fill: C.month, str(i))), [], [])).flatten())
#if cfg.review {
  v(1.5mm)
  align(right, link(<review>, label-text([Month review ›], C.month)))
}

// ---------- Month review ----------
// At the end of the month: how the goals went, a few numbers, what to keep.
#if cfg.review {
  pagebreak()
  tabs("Month")
  title([#first.display("[month repr:long]") review #metadata(none) <review>], C.month)
  table(columns: (4mm, 9mm, 9mm, 9mm, 1fr), rows: (4mm,) + (6mm,) * 5, stroke: thin + faint,
    inset: (x: 1mm), align: horizon,
    fill: (x, y) => if y == 0 { soft(C.month) },
    [], ..("Done", "Part", "Not").map(t => align(center, label-text(t, C.month))), label-text([Goal notes], C.month),
    ..range(1, 6).map(i => (align(center, text(6pt, weight: "bold", fill: C.month, str(i))),
      ..range(3).map(_ => align(center, checkbox(C.month))), [])).flatten())
  v(3mm)
  grid(columns: (1fr, 1fr, 1fr), column-gutter: 2mm,
    field("Average sleep"), field("Best habit"), field("Needs work"))
  v(3mm)
  for t in ("Wins", "Lessons", "Focus for next month") {
    block(width: 100%, height: 1fr, below: 2mm, [#label-text(t, C.month) #lines(1fr)])
  }
}

// ---------- Habits ----------
#pagebreak()
#tabs("Habits")
#title([Habits #metadata(none) <habits>], C.habits)
// Rows share what the names (measured) and the totals row leave of the page.
#let habit-head(h) = box(inset: (y: 1mm), rotate(90deg, reflow: true, text(6pt, weight: "bold", fill: C.habits, h)))
#context {
  let head = calc.max(0pt, ..habits.map(h => measure(habit-head(h)).height))
  let rowh = (usable - 16mm - head - 5mm) / 31
  // The last row is for counting the days each habit was done.
  table(columns: (8mm,) + (1fr,) * habits.len(), rows: (auto,) + (rowh,) * ndays + (5mm,),
    stroke: thin + faint, inset: 0pt, align: center + horizon,
    fill: (x, y) => if y == 0 or y > ndays { soft(C.habits) } else if day(y).weekday() >= 6 { weekend },
    [], ..habits.map(habit-head),
    ..range(1, ndays + 1).map(n => (
      text(5.3pt)[#n #h(0.4mm) #text(fill: luma(70), dayname(day(n)))],
      ..habits.map(_ => []),
    )).flatten(),
    label-text([Days], C.habits), ..habits.map(_ => table.cell(fill: white, [])))
}

// ---------- Sleep ----------
#pagebreak()
#tabs("Sleep")
#title([Sleep #metadata(none) <sleep>], C.sleep)
#let hours = (8, 9, 10, 11, 12, 1, 2, 3, 4, 5, 6, 7, 8, 9, 10)
#let rowh = (usable - 16mm - 6.5mm - 5mm - 5mm) / 31
#table(columns: (8mm,) + (1fr,) * hours.len() + (7mm,), rows: (3mm, 3.5mm) + (rowh,) * ndays + (5mm,),
  stroke: thin + faint, inset: 0pt, align: center + horizon,
  fill: (x, y) => if y <= 1 or y > ndays + 1 { soft(C.sleep) } else if day(y - 1).weekday() >= 6 { weekend },
  [], table.cell(colspan: 4, small[pm]), table.cell(colspan: 11, small[am]), small[hrs],
  [], ..hours.map(h => text(5pt, weight: "bold", fill: C.sleep, str(h))), [],
  ..range(1, ndays + 1).map(n => (
    text(5.3pt)[#n #h(0.4mm) #text(fill: luma(70), dayname(day(n)))],
    ..hours.map(_ => []), [],
  )).flatten(),
  table.cell(colspan: hours.len() + 1, align(right, pad(right: 1.5mm, label-text([Average], C.sleep)))),
  table.cell(fill: white, []))
#v(1.5mm)
#small[Shade the hours you slept. Write hours or a 1–5 quality score in the last column.]

// ---------- Money ----------
#let cols = (11mm, 1fr, 7mm, 16mm)
#let ledger-head = grid(columns: cols, inset: (x: 1mm, y: 1.2mm), fill: soft(C.money),
  ..("Date", "Item", "Cat", "Amount").map(t => label-text(t, C.money)))
// Whole rows only: the ledger stops at the last full line.
#let ledger = block(width: 100%, height: 1fr, layout(size => block(width: 100%,
  height: int(size.height / pitch) * pitch, ruled(pitch) + place(top, grid(columns: cols, rows: (100%,),
    ..range(4).map(i => box(width: 100%, height: int(size.height / pitch) * pitch,
      stroke: (right: if i < 3 { thin + faint } else { none }))))))))

#for p in range(ledger-pages) {
  pagebreak()
  tabs("Money")
  if p == 0 {
    title([Expenses #metadata(none) <money>], C.money)
    // each category its own colour; the letter goes in the Cat column
    grid(columns: (1fr,) * 3, row-gutter: 1.2mm,
      ..categories.map(((k, n, c)) => text(6pt, weight: "bold", fill: rgb(c))[#box(width: 3.6mm, height: 3.6mm,
        radius: 0.6mm, fill: rgb(c), align(center + horizon, text(fill: white, k))) #h(0.5mm) #n]))
    v(2.5mm)
  } else {
    title([Expenses], C.money)
  }
  ledger-head
  ledger
}

// ---------- Weeks ----------
#let dayh = (usable - 13mm) / 4
#let task-col(rowh, c) = {
  for _ in range(4) {
    block(height: rowh, width: 100%, below: 0pt, stroke: (bottom: thin + rule),
      align(bottom, pad(bottom: 1mm, checkbox(c))))
  }
}
#let dayrow(d, c) = block(width: 100%, height: dayh, breakable: false, below: 0pt, {
  let body = dayh - 9mm
  block(width: 100%, below: 0.8mm, fill: if d.weekday() >= 6 { weekend } else { soft(c) }, inset: (x: 1.5mm, y: 1mm), radius: 1mm,
    text(6.5pt, weight: "bold", fill: c, upper(d.display("[weekday repr:short] [day padding:none]")))
    + (if holiday(d) != none { h(1.5mm) + text(5.5pt, weight: "bold", fill: holiday-colour, holiday(d)) })
    + h(1fr) + text(5.5pt, weight: "medium", fill: luma(60), d.display("[month repr:short]")))
  grid(columns: (30%, 70%), rows: (body + 2.5mm,),
    grid.cell(stroke: (right: mid + c), inset: (right: 1.5mm), {
      block(height: 2.5mm, below: 0pt, small[To do])
      task-col(body / 4, c)
    }),
    grid.cell(inset: (left: 1.5mm), {
      block(height: 2.5mm, below: 0pt)
      for _ in range(4) { block(height: body / 4, width: 100%, below: 0pt, stroke: (bottom: thin + rule)) }
    }))
})
#for w in range(1, weeks + 1) {
  let s = week-start(w)
  let e = s + duration(days: 6)
  let c = week-colour(w)
  let name = [Week #w #text(8pt, weight: "medium", fill: luma(60))[· #s.display("[month repr:short] [day padding:none]") – #e.display("[month repr:short] [day padding:none]")]]
  pagebreak()
  tabs(str(w))
  title([#name #metadata(none) #label("w" + str(w))], c)
  for i in range(4) { dayrow(s + duration(days: i), c) }
  pagebreak()
  tabs(str(w))
  title(name, c)
  for i in range(4, 7) { dayrow(s + duration(days: i), c) }
  v(1mm); block(width: 100%, height: 1fr, [#label-text([NOTES], c) #v(0.8mm) #lines(1fr, p: 5.5mm)])
}

// ---------- Books ----------
// The cover with the stars under it; beside it the details and the progress bar.
#let progress(c) = {
  small[Progress]
  v(0.8mm)
  block(width: 100%, height: 6mm, stroke: mid + c, radius: 1mm, clip: true,
    grid(columns: (1fr,) * 10, ..range(10).map(i => box(width: 100%, height: 100%,
      stroke: (right: if i < 9 { thin + (if calc.rem(i, 5) == 4 { c } else { faint }) } else { none })))))
  block(width: 100%, height: 3mm, for (i, p) in ("0%", "50%", "100%").enumerate() {
    place(dx: i * 50% - (if i == 2 { 4.5mm } else if i == 1 { 2mm } else { 0mm }), dy: 0.6mm, small(p))
  })
}
#for b in range(books) {
  pagebreak()
  tabs("Books")
  if b == 0 { title([Books #metadata(none) <books>], C.books) } else { title([Books], C.books) }
  grid(columns: (30mm, 1fr), column-gutter: 3mm,
    {
      block(width: 100%, height: 38mm, stroke: mid + C.books, radius: 1mm, below: 1.5mm)
      align(center, for _ in range(5) { star(C.books); h(0.4mm) })
    },
    {
      field("Title"); v(1.6mm)
      field("Author"); v(1.6mm)
      grid(columns: (1fr, 1fr), column-gutter: 2mm, field("Started"), field("Finished"))
      v(2.5mm)
      progress(C.books)
    })
  v(2mm)
  lines(1fr)
}
