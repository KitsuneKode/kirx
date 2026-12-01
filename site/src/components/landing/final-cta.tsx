import { Mascot } from '../logo';
import { TryCommand } from './hero';

/** The closing night band: the zero-risk trial command and the mascot peeking from the corner. */
export function FinalCta() {
  return (
    <section aria-labelledby="final" className="night dark text-onbrand">
      <Mascot width={220} className="absolute -bottom-6 end-[max(1rem,calc((100%-1220px)/2+2rem))] hidden md:block" />
      <div className="relative mx-auto flex w-full max-w-[1220px] flex-col items-start gap-7 px-5 py-18 md:px-8 lg:py-24 lg:pe-72">
        <div>
          <h2 id="final" className="t-display hero-headline max-w-[15ch]">See it on your own screen.</h2>
          <p className="t-lead mt-4 max-w-[46ch] text-onbrand-soft">The trial opens an isolated kitty and leaves your setup alone. Close the window and it is gone.</p>
        </div>
        <TryCommand className="w-full max-w-[740px]" />
      </div>
    </section>
  );
}
