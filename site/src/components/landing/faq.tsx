import { facts } from '@/lib/facts';
import { IconChevronDown } from '@tabler/icons-react';

export const FAQ = [
  ['Is kirX Rex for Linux?', 'No, it is its own project that takes its cues from Rex. Rex ships a macOS app and, on Linux, only its server. kirX gives Linux an agent-aware workspace today, inside kitty. It does not yet have server-owned sessions, floating panes or remote hosts.'],
  ['Why the new name?', 'kittymux became kirX: a shorter name for what it grew into. The kittymux command, the KITTYMUX_ variables and your saved state all keep working; kirx is the same command under the new name.'],
  ['Does it send my data anywhere?', 'No. There is no server, no network listener and no always-on daemon. It reads pane text and agent state locally and never transmits it. Live usage quotas are opt-in.'],
  ['Will it type into my agents?', 'Notifications, the inbox and the panel never do: Jump moves focus, Dismiss hides a card. Only a key you press for it sends text, such as the one that sends a prompt to an agent pane.'],
  ['Which agents does it recognise?', `${facts.agents.length} agent CLIs are in its table. Claude Code, Codex and Devin have been checked against live sessions. Some others follow each tool's documented hints, and a few get only their logo and what their hooks or window title report. The platforms page says which is which.`],
  ['Do I have to leave tmux?', 'No. tmux stays for remote work, and its keys pass through while it has focus. kirX is for the terminal in front of you. The migration guide maps tmux and zellij keys to kirX.'],
  ['Does it need Wayland?', 'Only the docked panel does (it needs wlr-layer-shell). The tab bar, the scanner and the deck were tested on X11 in a virtual display.'],
] as const;

export function Faq() {
  return (
    <section aria-labelledby="faq" className="mx-auto w-full max-w-[880px] px-5 py-16 md:px-8 lg:py-24">
      <h2 id="faq" className="t-h2">Questions people ask first</h2>
      <div className="mt-8 divide-y divide-line border-y border-line">
        {FAQ.map(([q, a]) => (
          <details key={q} className="group">
            <summary className="flex min-h-12 cursor-pointer list-none items-center justify-between gap-4 py-3 t-h3 !text-[1.125rem] marker:hidden [&::-webkit-details-marker]:hidden">
              {q}
              <IconChevronDown aria-hidden="true" className="size-5 shrink-0 text-mute transition-transform duration-150 group-open:rotate-180 motion-reduce:transition-none" stroke={1.75} />
            </summary>
            <p className="t-body max-w-[60ch] pb-4 text-mute">{a}</p>
          </details>
        ))}
      </div>
    </section>
  );
}
