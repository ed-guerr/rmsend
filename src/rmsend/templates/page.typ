// pandoc template: a Typst document sized to fill a reMarkable screen.
// rmsend passes the page size, margins and font size for the chosen device
// (see devices.py). Sizes below are in em so they scale with the font.
// Greys and colours are kept dark: the colour e-ink screen shows them paler.

#let horizontalRule = line(start: (20%, 0%), end: (80%, 0%), stroke: 0.5pt + luma(80))
#let divider = if "divider" in std { divider } else { horizontalRule }

$if(highlighting-definitions)$
$highlighting-definitions$
$endif$

#set document(title: [$title$])
#set page(
  width: $page-width$,
  height: $page-height$,
  // The device draws its own "page x of y" over the bottom of the screen, so
  // leave that strip empty and skip a page number of our own.
  margin: (left: $margin-left$, right: $margin-right$, top: $margin-top$, bottom: $margin-bottom$),
)
#set text(font: ("Charter", "Libertinus Serif"), size: $font-size$, lang: "en", hyphenate: true)
#set par(justify: false, leading: 0.58em, spacing: 0.95em)
#set terms(hanging-indent: 1.2em)
#set list(indent: 0.3em)
#set enum(indent: 0.3em)

#show heading: set text(weight: "bold")
#show heading: set block(above: 1.2em, below: 0.6em)
#show heading.where(level: 1): set text(size: 1.3em)
#show heading.where(level: 2): set text(size: 1.15em)
#show heading.where(level: 3): set text(size: 1.05em)
#show heading: it => block(sticky: true, it)

#show raw: set text(font: ("Menlo", "DejaVu Sans Mono"), size: 0.72em)
#show raw.where(block: true): it => block(
  width: 100%, fill: luma(242), inset: 4pt, radius: 2pt, it,
)
#show link: set text(fill: rgb("#1e3a8a"))
#show quote.where(block: true): it => block(
  width: 100%, inset: (left: 6pt, y: 2pt), stroke: (left: 1.5pt + luma(90)), it.body,
)
#show table: set text(size: 0.75em)
#set table(inset: 3pt, stroke: 0.4pt + luma(90))
#show figure.caption: set text(size: 0.8em, fill: luma(25))
#show footnote.entry: set text(size: 0.75em)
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

$if(cover-file)$
#include "$cover-file$"
$endif$
#block(width: 100%, below: 0.9em)[
  #set par(justify: false)
  #text(size: 1.5em, weight: "bold", hyphenate: false)[$title$]
$if(author)$
  #v(1pt)
  #text(size: 0.85em)[$for(author)$$author$$sep$, $endfor$]
$endif$
$if(byline)$
  #v(1pt)
  #text(size: 0.75em, fill: luma(40))[$byline$]
$endif$
$if(source)$
  #linebreak()
  #text(size: 0.7em)[#link("$source$")[Original]]
$endif$
]
#line(length: 100%, stroke: 0.5pt + luma(80))

$body$
