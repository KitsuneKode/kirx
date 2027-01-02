---
name: kittymux-ui
description: Design or change anything kirX draws (the sidebar, the card with its pages, pane headers) so it stays one calm system. Use before touching python/tab_bar.py, kittymux_barpx.py, kittymux_cardpx.py, palette-kit.py or the shader, or when something looks unfinished or too busy.
---

# kirX UI

The target and the rules are in `docs/design/PARITY.md`: level with Rex for Mac, element by element, with the sizes and what is built today. Read it first. Which file draws what: `docs/agents/layout.md`, "The look". How kitty behaves underneath: `docs/agents/conventions.md`.

## Before you change something

1. Which row of the table in PARITY.md does this move from "Today" to "Target"? Update that row in the same commit.
2. Something new that is not in the table has to answer "where am I?" or "does anything need me?". If it does not, leave it out. Fixing or tidying what is already there, such as the settings or themes page, is always fine.
3. Look at the reference beside our picture at the same size before you start, and write down what differs.

## Rules

- **Colour of state:** the accent means something needs you, red is a failure, green is finished. A program's tile has its own colour and never says anything about state.
- **A state can be read without colour:** each has its own shape, from `kittymux_barpx.state_mark`.
- **Sizes are named constants** at the top of the module that draws. Never write a new number in a draw function.
- **Text that is too long** fades (drawn) or is cut at a word (text). The name outranks the path, the path outranks the branch.
- **Motion** runs in a shader, starts from something the user did, is short, and ends. Nothing repaints at rest.
- **The text twin stays complete and correct,** but it does not hold the drawn version back.
- **Words are plain and short.** No file names, flags or internal names on the screen.

## Verify

`bash tests/look.sh dark OUT eight eight-26 two four rail palette activity` and the same with `light`. Read every picture at full size. `KITTYMUX_PXBAR=0` draws the text twin, `KMX_TREE` another checkout for a before picture, `KMX_CPU=10` the cost at rest. Then `python3 -m unittest discover -s tests` and the rigs in `docs/agents/verify.md` for the part you touched. Put the pictures beside the reference. Say which ones you looked at and what still differs. The author does not sign off their own picture.
