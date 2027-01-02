# Draft: with a custom shader on, kitty draws a frame for every key, before the letter is there

Status: **a draft for the kitty issue tracker, not filed.** Measured with kitty 0.51.1 under X11 and Wayland. kirX works around the half it can reach (`python/kittymux_letter.py`); the other half (the frame when the key goes up) can only go in kitty.

## Title

Custom shaders: a static pipeline (`animation_step 0`) is drawn for every key press and release, also when no group uses `user-activity`

## What happens

Put any static shader on and type into a shell. kitty draws three frames for a letter: one when the key goes down, before the program could answer; one with the letter; one when the key goes up. Without a shader it draws one. Ten letters, frames counted at `glXSwapBuffers`:

| kitty 0.51.1 | key down | key up |
|---|---|---|
| no custom shader | 1 | 0 |
| static shader | **2** | **1** |
| static shader, with the patch below | 1 | 0 |

Where a full-window shader takes longer than a refresh (a laptop's chip at its resting clock, 2560x1600), the letter waits behind the useless frame. In our case that was about half of the 66 ms between the key and the letter.

## Why

1. `key_callback` (`kitty/glfw.c`) sets `SHADER_ANIM_EVENT_USER_ACTIVITY` in the window's `shader_anim_event_registry` for press and release, and asks for a tick.
2. `custom_shader_needs_render` (`kitty/shaders.c`) ends with `return event_mask != 0 || …` once a static group is active: any event is enough, whether or not a group in the pipeline names it.
3. The program's output arrives after that tick, and with it the second frame.

The comment there says that static groups only need a frame "when an event may have changed what they draw". A key changes nothing that a shader can read, so user activity only matters to a pipeline that starts, stops or toggles on it.

Pointer motion raises the same event, and there a frame IS needed, because shaders read `mouse_pos`. The patch asks for that frame where the pointer moves.

## Patch

```diff
diff --git a/kitty/glfw.c b/kitty/glfw.c
index d2d4243..4d1361b 100644
--- a/kitty/glfw.c
+++ b/kitty/glfw.c
@@ -714,6 +714,8 @@ on_mouse_position_update(double x, double y) {
     global_state.callback_os_window->cursor_blink_zero_time = now;
     global_state.callback_os_window->user_is_idle = false;
     global_state.callback_os_window->shader_anim_event_registry |= (1u << SHADER_ANIM_EVENT_USER_ACTIVITY);
+    // custom shaders can read the position of the pointer
+    if (global_state.callback_os_window->shader_anim.has_active_shaders) global_state.callback_os_window->needs_render = true;
     set_os_window_mouse_position(global_state.callback_os_window, x, y);
     global_state.callback_os_window->has_received_cursor_pos_event = true;
     if (is_window_ready_for_callbacks()) mouse_event(-1, global_state.mods_at_last_key_or_button_event, -1);
@@ -791,6 +793,7 @@ touch_move_mouse(OSWindow *osw, double x, double y, int mods) {
     osw->cursor_blink_zero_time = now;
     osw->user_is_idle = false;
     osw->shader_anim_event_registry |= (1u << SHADER_ANIM_EVENT_USER_ACTIVITY);
+    if (osw->shader_anim.has_active_shaders) osw->needs_render = true;
     set_os_window_mouse_position(osw, x, y);
     osw->has_received_cursor_pos_event = true;
     if (is_window_ready_for_callbacks()) mouse_event(-1, mods, -1);
diff --git a/kitty/shaders.c b/kitty/shaders.c
index 72c50ac..4f0c0f8 100644
--- a/kitty/shaders.c
+++ b/kitty/shaders.c
@@ -1017,6 +1017,16 @@ fire_custom_shader_user_event(const char *name, id_type os_window_id) {
     return true;
 }
 
+// Whether any group in the pipeline is started, stopped or toggled by the specified events
+static bool
+pipeline_uses_events(ShaderAnimEventMask events) {
+    for (size_t i = 0; i < custom_shaders.end.num_groups; i++) {
+        const CustomShaderGroup *cg = custom_shaders.end.groups + i;
+        if ((cg->animation_start_events | cg->animation_end_events | cg->animation_toggle_events) & events) return true;
+    }
+    return false;
+}
+
 // Decide whether the custom shader layer needs a frame drawn this tick, given
 // the cached state from the previous tick and the state just recomputed by
 // update_custom_shader_animations(). Kept separate from the renderer so it can
@@ -1035,6 +1045,11 @@ custom_shader_needs_render(const ShaderAnimState *before, const ShaderAnimState
     // Animated groups need periodic frames. Static groups (animation_step 0)
     // only need one when an event may have changed what they draw; everything
     // else that changes the screen requests a redraw through other paths.
+    // A key press or release changes nothing a shader can read, so it needs no
+    // frame of its own unless a group uses it: whatever the program in the
+    // window does with the key is drawn when its output arrives.
+    const ShaderAnimEventMask activity = 1u << SHADER_ANIM_EVENT_USER_ACTIVITY;
+    if ((event_mask & activity) && !pipeline_uses_events(activity)) event_mask &= ~activity;
     return event_mask != 0 || after->min_step < MONOTONIC_T_MAX;
 }
 
diff --git a/kitty_tests/slang.py b/kitty_tests/slang.py
index cdf1b12..ec9c53b 100644
--- a/kitty_tests/slang.py
+++ b/kitty_tests/slang.py
@@ -77,6 +77,8 @@ def needs_render(before, after, events=0, now=NOW):
         # A static group only redraws when an event may have changed its output.
         self.assertFalse(needs_render(static, static))
         self.assertTrue(needs_render(static, static, events=1))
+        # A key press is not such an event when no group uses user-activity.
+        self.assertFalse(needs_render(static, static, events=1 << 7))
         # An animated group redraws every tick...
         self.assertTrue(needs_render(animating, animating))
         # ...and gets one final frame after it stops, so the effect is cleared.
```

`kitty_tests/slang.py` passes with it, and the new assertion fails without the change in `shaders.c`.

## Not covered

- A key can hide the pointer (`mouse_hide_wait`), which changes `mouse_pointer_hidden`. With the patch a shader sees that in the next frame, normally the one with the letter.
- The patch was tried on X11 with software drawing, counts only. macOS and touch input were not tried.

## Reproduction

`bash tests/smoke_frames.sh` in this repository counts the frames in a private kitty.
