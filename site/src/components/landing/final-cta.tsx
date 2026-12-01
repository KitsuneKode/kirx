import { Mascot } from '../logo';
import { TryCommand } from './hero';

/** The closing band: night again, the one command that costs nothing, and the kitten growing out of the corner. */
export function FinalCta() {
  return (
    <section aria-labelledby="final" className="night dark text-onbrand">
      <Mascot width={230} className="absolute -bottom-6 end-[max(1rem,calc((100%-1280px)/2+2rem))] hidden md:block" />
      <div className="relative mx-auto flex w-full max-w-[1280px] flex-col items-start gap-8 px-5 py-20 md:px-8 lg:py-28 lg:pe-80">
        <div>
          <h2 id="final" className="t-display max-w-[16ch]">See it on your own screen.</h2>
          <p className="t-lead mt-4 max-w-[46ch] text-onbrand-soft">The trial opens a kitty of its own and leaves your setup alone. Close the window and it is gone.</p>
        </div>
        <TryCommand className="w-full max-w-[720px]" />
      </div>
    </section>
  );
}
