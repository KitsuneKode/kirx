import { facts } from '@/lib/facts';
import { IconChevronDown } from '@tabler/icons-react';

export const FAQ = [
  ['Do I need a Rex server?', 'No. Ordinary tabs and sessions run inside kitty. If you want processes to keep running after kitty closes, connect to an optional Rex server with kirx rex workspace.'],
  ['Why the new name?', 'kittymux became kirX: a shorter name for what it grew into. The kittymux command, the KITTYMUX_ variables and your saved state all keep working; kirx is the same command under the new name.'],
  ['Does it send my data anywhere?', 'Agent detection runs locally. Live usage quotas contact providers only when enabled. Rex workspaces use the server you choose.'],
  ['Will it type into my agents?', 'Only words you wrote, into its prompt, and you press Enter. Allow and Deny go to the permission hook of Claude Code, Codex or Devin, for exactly the request you read. Without the hook, Deny presses Escape. Anything else opens the pane.'],
  ['Which agents does it recognise?', `${facts.agents.length} agent CLIs are in its table. Claude Code, Codex and Devin have been checked against live sessions. Some others follow each tool's documented hints, and a few get only their logo and what their hooks or window title report. The platforms page says which is which.`],
  ['Do I have to leave tmux?', 'No. tmux stays for remote work, and its keys pass through while it has focus. kirX is for the terminal in front of you. The migration guide maps tmux and zellij keys to kirX.'],
  ['Does it need Wayland?', 'No. It works wherever kitty does on Linux. The sidebar, the card and the agent scanner are tested on X11 in a virtual display and used daily on Wayland.'],
] as const;

export function Faq() {
  return (
    <section aria-labelledby="faq" className="mx-auto w-full max-w-[1220px] px-5 py-16 md:px-8 lg:py-22">
      <div className="grid gap-10 lg:grid-cols-12">
        <div className="lg:col-span-4">
          <h2 id="faq" className="t-h2">Questions people ask first</h2>
          <p className="t-body mt-3 max-w-[34ch] text-mute">Short answers on privacy, compatibility and how kirX sits beside tmux.</p>
        </div>
        <div className="divide-y divide-line border-y border-line lg:col-span-8">
          {FAQ.map(([q, a]) => (
            <details key={q} className="group">
              <summary className="flex min-h-14 cursor-pointer list-none items-center justify-between gap-4 py-3.5 t-h3 !text-[1.0625rem] transition-colors duration-150 hover:text-link marker:hidden [&::-webkit-details-marker]:hidden">
                {q}
                <IconChevronDown aria-hidden="true" className="size-5 shrink-0 text-mute transition-transform duration-200 ease-[var(--ease-out)] group-open:rotate-180 motion-reduce:transition-none" stroke={1.75} />
              </summary>
              <p className="t-body max-w-[64ch] pb-5 text-mute">{a}</p>
            </details>
          ))}
        </div>
      </div>
    </section>
  );
}
