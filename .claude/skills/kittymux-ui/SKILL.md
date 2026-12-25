---
name: kittymux-ui
description: Design or change anything kirX draws (the sidebar, the card with its pages, pane headers) so it stays one calm system. Use before touching python/tab_bar.py, kittymux_barpx.py, kittymux_cardpx.py, palette-kit.py or the shader, or when something looks unfinished or too busy.
---

# kirX UI

The rules are in `docs/design/REX-CLOSE.md`: the idea, the sizes, the marks and the surfaces that stay. Read it first. Which file draws what: `docs/agents/layout.md`, "The look". How kitty behaves underneath: `docs/agents/conventions.md`.

## Before you add something

1. Can the thing be removed instead? Can a row that is already there say it?
2. Does it answer "where am I?" or "does anything need me?" If not, it belongs on a page of the card, or nowhere.
3. Is it a border, a badge, a count, a second colour or a new window? Then the answer is no, unless the design page is changed first with the reason.

## Rules

- **One accent, one meaning:** something needs you. Red is a failure. The rest is ink in three strengths.
- **One mark per row,** from `kittymux_barpx.state_mark`. A row must be readable without colour: every state has its own shape.
- **Sizes come from the constants** at the top of `kittymux_barpx.py`: steps of 8, one radius. Never write a new number in a draw function.
- **A row grows only when it has to:** a second line for a question or a failure.
- **Text that is too long** fades (drawn) or is cut at a word (text). The name outranks the path, the path outranks the branch.
- **Nothing moves by itself.** A change of state is one redraw.
- **Both twins say the same.** A change to the picture is made in the text version too, and the other way round.
- **Words are plain and short.** No file names, flags or internal names on the screen.

## Verify

`bash tests/look.sh dark OUT eight eight-26 rail palette activity` and the same with `light`. Read every picture at full size. `KITTYMUX_PXBAR=0` draws the text twin, `KMX_TREE` another checkout for a before picture, `KMX_CPU=10` the cost at rest. Then `python3 -m unittest discover -s tests` and the rigs in `docs/agents/verify.md` for the part you touched. Say which pictures you looked at.
