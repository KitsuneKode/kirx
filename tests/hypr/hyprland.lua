-- The private Hyprland of tests/hyprland.sh. Modes come from KMX_MODES ("2560x1440@165x1.3333 …"), one output each.
-- plain: nothing of the compositor's own, so a picture can be laid beside the Xvfb one. desk: gaps, rounding, blur and shadow as on a used desktop.
local desk = os.getenv("KMX_STYLE") == "desk"
local i = 0
for size, hz, scale in string.gmatch(os.getenv("KMX_MODES"), "(%d+x%d+)@([%d.]+)x([%d.]+)") do
    i = i + 1
    local s = tonumber(scale)
    if math.abs(s - 4 / 3) < 0.01 then s = 4 / 3 end
    hl.monitor({ output = "WAYLAND-" .. i, mode = size .. "@" .. hz, position = "auto", scale = s })
end
hl.config({
    general = { gaps_in = desk and 5 or 0, gaps_out = desk and 10 or 0, border_size = desk and 2 or 0, layout = "dwindle" },
    decoration = {
        rounding = desk and 22 or 0,
        shadow = { enabled = desk },
        blur = { enabled = desk, size = 5, passes = 2 },
    },
    animations = { enabled = false },
    misc = { disable_hyprland_logo = true, disable_splash_rendering = true, force_default_wallpaper = 0, background_color = "rgba(20262bff)",
             focus_on_activate = false, disable_watchdog_warning = true },
    input = { follow_mouse = 1 },
    cursor = { invisible = true },
    input = { follow_mouse = 1 },
    xwayland = { enabled = false },
    ecosystem = { no_update_news = true, no_donation_nag = true },
    debug = { disable_logs = false },
})
-- plain windows float, so a rig may size them to the pixel like on Xvfb; on the desk they are tiled, like a used kitty
if not desk then hl.window_rule({ name = "plain", match = { class = ".*" }, float = true, move = "0 0", size = "monitor_w monitor_h" }) end
