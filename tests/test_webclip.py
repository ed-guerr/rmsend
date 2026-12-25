from rmsend import webclip

PARSOID = """<html><head><title>Fourier - Wikipedia</title></head><body>
<div class="mw-parser-output"><p>The transform of
<math class="mwe-math-element mwe-math-element-inline" data-mw='{"name":"math","body":{"extsrc":"f(x)"}}'>
<mi>f</mi></math> is defined below, and this paragraph is long enough to count as content
for the readability heuristics that look for real article text.</p>
<p><math class="mwe-math-element mwe-math-element-block" data-mw='{"name":"math","body":{"extsrc":"\\\\hat f(\\\\xi)=\\\\int f"}}'>
<mi>x</mi></math></p>
<p>Another long paragraph so the extraction has enough text to work with and keeps the
article body intact for this test of the math handling.</p></div></body></html>"""


def test_wikipedia_parsoid_math_becomes_tex():
    body = webclip.clip_html(PARSOID, "https://en.wikipedia.org/wiki/Fourier").body
    assert "$f(x)$" in body
    assert "$$\n\\hat f(\\xi)=\\int f\n$$" in body
