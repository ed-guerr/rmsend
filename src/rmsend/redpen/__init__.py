"""Red-pen editing: a Markdown file sent to the device to mark up with
proofreading marks, and the marks brought back as changes to accept or skip.

Sending lays the text out on wide pages (the device held sideways): numbered
lines with room between them, a ¶ number on every paragraph, a margin column
for notes, and a "new order" box on the first page. The PDF carries the source
text and where every word is on the page, so each word on the page is tied to
the characters of the file it came from.

Bringing the marks back (see marks.py-style geometry below) works out what each
pen stroke is from where it sits: a flat stroke through words is a
strike-through, a caret between words an insertion point, a loop round words a
circle, and so on. Only the handwritten words (replacements, insertions, margin
notes) go to the local model, each with the printed text around it.

The parts: source (the Markdown, word by word), layout (the pages and the
embedded layout), marks (strokes and what they are), reading (the local model
for handwriting), changes (marks to edits, and applying them) and review
(rewording, practice, review in the terminal, state).
"""

from .changes import (  # noqa: F401
    KEYWORDS,
    Change,
    Conflict,
    Remap,
    _blocks_span,
    _delete_span,
    _expand_markup,
    _fix_order,
    _insert_point,
    _loose_notes,
    _move_dest,
    _nearest_line,
    _order_change,
    _short,
    _span,
    apply,
    changes_from,
    instruction,
    overlaps,
    primitives,
)
from .layout import (  # noqa: F401
    BOTTOM,
    EMBED_NAME,
    FOLDER,
    FONT_PT,
    GAP,
    KEY,
    KEY_TITLE,
    KIND,
    LAYOUT_VERSION,
    LEFT,
    MM_PER_PT,
    NOTES_W,
    ORDER_BOX_H,
    PREFIX,
    SUBJECT,
    TEMPLATE,
    TOP,
    Built,
    _key_page,
    _locate,
    _norm,
    _word_markup,
    build,
    columns,
    page_size,
    read_layout,
    sha,
    typst_body,
)
from .marks import (  # noqa: F401
    Layout,
    Mark,
    Note,
    Stroke,
    _after,
    _attach,
    _before,
    _bracket_group,
    _classify,
    _cluster,
    _dist,
    _group_box,
    _has_feet,
    _join_lines,
    _line_x0,
    _line_x1,
    _lone_mark,
    _merge_strikes,
    _overlap_1d,
    _pair_brackets,
    find_marks,
    page_strokes,
)
from .reading import (  # noqa: F401
    PROMPT_ORDER,
    PROMPT_PAGE,
    PROMPT_VERSION,
    _context,
    _words,
    prompt_insert,
    prompt_loose,
    prompt_note,
    prompt_replace,
    read_note,
)
from .review import (  # noqa: F401
    ASKS,
    _ask,
    _plain,
    backup,
    changed_ranges,
    changed_tokens,
    load_state,
    parse_options,
    practice,
    preview,
    review,
    rewrite_prompt,
    save_state,
    score,
    state_path,
)
from .source import (  # noqa: F401
    CALLOUT,
    COMMENT,
    FENCE,
    HEADING,
    IMAGE_LINE,
    ITEM,
    QUOTE,
    TABLE,
    Block,
    Source,
    Token,
    _display,
    _raw,
    _tokens,
    front_matter_end,
    parse,
)
