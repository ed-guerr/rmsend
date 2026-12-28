// rmsend forms: a page to write a note on. forms.py lays out every element
// (positions in mm from the page's top left) and writes form.json next to
// this file; this file only draws them.
#let cfg = json("form.json")
#let pg = cfg.page
#let c = rgb(cfg.colour)
#let soft = c.lighten(80%)
#let pitch = cfg.pitch * 1mm
#let thin = 0.6pt
#let mid = 0.9pt
#let rule = luma(110)

#set document(title: cfg.title)
#set page(width: pg.width * 1mm, height: pg.height * 1mm, margin: 0pt)
#set text(font: ("Avenir Next", "Helvetica Neue", "DejaVu Sans"), size: 7pt, weight: "medium", fill: black, lang: "en")
#set par(spacing: 0pt)
#show heading: it => text(12pt, weight: "bold", fill: c, it.body)

#let at(e, body) = place(top + left, dx: e.x * 1mm, dy: e.y * 1mm, body)
#let mm(v) = v * 1mm

#let star(size) = {
  let pts = range(10).map(i => {
    let r = if calc.rem(i, 2) == 0 { size / 2 } else { size / 5 }
    let a = -90deg + i * 36deg
    (size / 2 + r * calc.cos(a), size / 2 + r * calc.sin(a))
  })
  polygon(stroke: mid + c, ..pts)
}

#let draw(e) = {
  let k = e.k
  if k == "pill" {
    at(e, box(width: mm(e.w), height: mm(e.h), fill: c, radius: 1mm,
      align(center + horizon, text(6pt, weight: "bold", fill: white, tracking: 0.4pt, e.text))))
  } else if k == "tab" {
    at(e, link(label("p" + str(e.n)), box(width: mm(e.w), height: mm(e.h), radius: 1mm,
      fill: if e.cur { c } else { soft },
      align(center + horizon, text(5.5pt, weight: "bold", fill: if e.cur { white } else { c }, str(e.n))))))
  } else if k == "heading" {
    at(e, box(width: mm(e.w), height: mm(e.h), stroke: (bottom: mid + c), heading(e.text)))
  } else if k == "small" {
    at(e, text(5.8pt, weight: "bold", fill: c, e.text))
  } else if k == "text" {
    at(e, text(6.5pt, weight: "bold", e.text))
  } else if k == "number" {
    at(e, text(10pt, weight: "bold", fill: c, e.text))
  } else if k == "line" {
    at(e, line(length: mm(e.w), stroke: thin + rule))
  } else if k == "lines" {
    let n = int(e.h * 1mm / pitch)
    let stroke = if e.at("strong", default: false) { mid + c } else { thin + rule }
    at(e, box(width: mm(e.w), height: mm(e.h), {
      for i in range(1, n + 1) { place(dy: i * pitch, line(length: 100%, stroke: stroke)) }
    }))
  } else if k == "check" {
    at(e, box(width: mm(e.w), height: mm(e.h), stroke: mid + c, radius: 0.4mm))
  } else if k == "star" {
    at(e, box(width: mm(e.w), height: mm(e.h), star(mm(e.w))))
  }
}

#for (i, els) in cfg.pages.enumerate() {
  if i > 0 { pagebreak() }
  [#metadata(none) #label("p" + str(i + 1))]
  for e in els { draw(e) }
}
