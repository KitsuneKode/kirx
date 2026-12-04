import { facts } from '@/lib/facts';

export function HowItKnows() {
  return (
    <section aria-labelledby="how" className="border-y border-line bg-card py-16 lg:py-22">
      <div className="mx-auto w-full max-w-[1220px] px-5 md:px-8">
        <div className="flex flex-col justify-between gap-4 lg:flex-row lg:items-end">
          <h2 id="how" className="t-h2 max-w-[20ch]">How it knows, and why you can trust it</h2>
          <p className="t-body max-w-[54ch] text-mute">
            kirX reads the bottom of each agent’s screen twice a second and combines it with the agent’s own hooks. Every state needs <strong className="font-semibold text-ink">evidence</strong>: a quiet screen is never “waiting”, and an interrupted turn is never “finished”.
          </p>
        </div>

        <ul className="mt-10 grid gap-3.5 sm:grid-cols-2 lg:grid-cols-12">
          {facts.states.map((s, idx) => (
            <li key={s.id} className={`flex flex-col gap-3 rounded-2xl bg-page p-5 shadow-[inset_0_0_0_1px_var(--line)] ${idx < 4 ? 'lg:col-span-3' : 'lg:col-span-4'}`}>
              <div className="flex items-center justify-between gap-2">
                <span className="t-h3 !text-[1.0625rem]">{s.title}</span>
                <span className="inline-flex size-8 items-center justify-center rounded-lg bg-card-hi font-mono text-base text-ink" aria-label={`glyph for ${s.title}`}>
                  {s.glyph || '·'}
                </span>
              </div>
              <p className="t-small text-mute">{s.meaning}</p>
            </li>
          ))}
        </ul>
      </div>
    </section>
  );
}
