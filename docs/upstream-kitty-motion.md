# Draft: what a custom shader cannot move in kitty

Status: **notes for the kitty issue tracker, not filed.** Read in the source of kitty 0.51.1. kirX's motion (`python/kittymux_motion.py`) works around what it can. This is what it cannot, and the smallest change that would help.

| What stays out of reach | Why, in 0.51.1 | What would help |
|---|---|---|
| A static group that draws for 150 ms and ends by itself | Only an animated group has an end (`group_is_animated`, `kitty/shaders.c:614`; `custom_shader_needs_render`, `:1025`). kirX asks for frames from a Python timer instead | Let a static pipeline say how long it goes on after an event |
| An animated group beside the static one, for nothing | Two groups need a second 16-bit texture as large as the window (`shaders.c:2879`; 33 MB at 2560x1600), and the last active one always draws the whole window, whatever its `viewport` (`:3398-3430`) | Draw a last group with a viewport over the group before it, in place |
| A value of our own for each window | The shader's data has a fixed list (`shaders/custom/types.slang:6-133`). kirX writes its numbers into the space around the focused cells, which a scrollbar and a progress bar are placed from (`shaders.c:1892`, `:2061`), so it has to stand back for both | Four floats for each OS window that Python can set |
| The pane that had the focus before | The data names the active window only (`types.slang:24`) | Its rectangle and the time of the change |
| A card that fades in as a whole, or a true crossfade | The shader gets the finished window. What was under the card is gone, and a kept texture is another window in graphics memory | The layers below an overlay as a texture, when a group asks |
| A pane or the sidebar that slides | The text grid takes its new size in one step (`kitty/window.py:1198-1207`) | A drawing offset for a window, apart from its size |
| A drop preview in a neutral colour | kitty fills it with a quarter of the flash colour (`draw_drag_preview_overlay`, `shaders.c:1586-1617`). kirX takes it away and draws its own | A colour option |
| Hover in the tab bar from Python | Pointer moves over the bar end in C (`kitty/mouse.c:1205-1206`, `:1558`) | A callback when the tab under the pointer changes |

The extra frames a static shader causes for keys are in [a draft of their own](upstream-kitty-frame-per-key.md).
