// pandoc template: a Typst document sized for the reMarkable Paper Pro Move.
// Screen: 1696 x 954 px at 264 ppi = 163.2 x 91.8 mm, so one page fills it.

#let horizontalRule = line(start: (20%, 0%), end: (80%, 0%), stroke: 0.4pt + luma(150))
#let divider = if "divider" in std { divider } else { horizontalRule }

$if(highlighting-definitions)$
$highlighting-definitions$
$endif$

#set document(title: [$title$])
#set page(
  width: 91.8mm,
  height: 163.2mm,
  // The Move draws its own "page x of y" over the bottom of the screen, so
  // leave that strip empty and skip a page number of our own.
  margin: (left: 5mm, right: $right-margin$, top: 6mm, bottom: 13mm),
)
#set text(font: ("Charter", "Libertinus Serif"), size: 10pt, lang: "en", hyphenate: true)
#set par(justify: false, leading: 0.58em, spacing: 0.95em)
#set terms(hanging-indent: 1.2em)
#set list(indent: 0.3em)
#set enum(indent: 0.3em)

#show heading: set text(weight: "bold")
#show heading: set block(above: 1.2em, below: 0.6em)
#show heading.where(level: 1): set text(size: 13pt)
#show heading.where(level: 2): set text(size: 11.5pt)
#show heading.where(level: 3): set text(size: 10.5pt)
#show heading: it => block(sticky: true, it)

#show raw: set text(font: ("Menlo", "DejaVu Sans Mono"), size: 7.2pt)
#show raw.where(block: true): it => block(
  width: 100%, fill: luma(242), inset: 4pt, radius: 2pt, it,
)
#show link: set text(fill: rgb("#1d4ed8"))
#show quote.where(block: true): it => block(
  width: 100%, inset: (left: 6pt, y: 2pt), stroke: (left: 1.5pt + luma(170)), it.body,
)
#show table: set text(size: 7.5pt)
#set table(inset: 3pt, stroke: 0.3pt + luma(180))
#show figure.caption: set text(size: 8pt, fill: luma(80))
#show footnote.entry: set text(size: 7.5pt)
// Shrink display equations and tables wider than the column instead of
// letting them run off the page.
#let fit-width(it) = layout(size => {
  let w = measure(it).width
  if w > size.width {
    let k = size.width / w * 100%
    scale(x: k, y: k, reflow: true, it)
  } else { it }
})
#show math.equation.where(block: true): fit-width
#show table: fit-width
// Never let a picture run past the text column.
#show image: it => layout(size => {
  let natural = measure(it)
  if natural.width > size.width { box(width: size.width, image(it.source, width: 100%)) } else { it }
})

#block(width: 100%, below: 0.9em)[
  #set par(justify: false)
  #text(size: 15pt, weight: "bold", hyphenate: false)[$title$]
$if(author)$
  #v(1pt)
  #text(size: 8.5pt)[$for(author)$$author$$sep$, $endfor$]
$endif$
$if(byline)$
  #v(1pt)
  #text(size: 7.5pt, fill: luma(90))[$byline$]
$endif$
$if(source)$
  #linebreak()
  #text(size: 7pt)[#link("$source$")[Original]]
$endif$
]
#line(length: 100%, stroke: 0.4pt + luma(170))

$body$
